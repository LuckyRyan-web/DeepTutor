"""Independent 3-question exam generation and 4-dimensional grading service."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from deeptutor.learning.models import KnowledgePoint, LearningEvidence, LearningProgress, TutorNodeState
from deeptutor.learning.policy import find_knowledge_point, is_kp_unlocked, next_objective
from deeptutor.learning.review_strategy import scheduler_for_path
from deeptutor.learning.tutor_gate import evaluate_four_dim_gate
from deeptutor.learning.tutor_llm import complete_tutor_json, resolve_tutor_llm
from deeptutor.learning.tutor_notes import generate_node_note, generate_node_summary
from deeptutor.learning.tutor_profile import recheck_kp_mistakes
from deeptutor.learning.tutor_prompts import tutor_prompt
from deeptutor.learning.tutor_scaffold import strip_status_line

logger = logging.getLogger(__name__)


async def extract_path_transcript(
    store: Any,
    path_id: str,
    *,
    session_id: str = "",
    max_chars: int = 12_000,
) -> str:
    """Read conversation transcript for a path's active/latest study session."""
    target_session_id = str(session_id or "").strip()
    if not target_session_id:
        session_ids = await asyncio.to_thread(store.list_session_ids, path_id)
        if session_ids:
            target_session_id = str(session_ids[0])
    if not target_session_id:
        return ""
    try:
        from deeptutor.services.session import get_session_store

        session_store = get_session_store()
        session = await session_store.get_session_with_messages(target_session_id)
    except Exception as exc:
        logger.debug("Could not read session transcript for %s: %s", target_session_id, exc)
        return ""
    if not session:
        return ""
    lines: list[str] = []
    for msg in session.get("messages") or []:
        role = str(msg.get("role") or "")
        if role not in {"user", "assistant"}:
            continue
        content = str(msg.get("content") or "").strip()
        if role == "assistant":
            content = strip_status_line(content)
        if not content:
            continue
        speaker = "学习者" if role == "user" else "私教"
        lines.append(f"{speaker}: {content}")
    joined = "\n\n".join(lines)
    return joined[-max_chars:] if len(joined) > max_chars else joined


def _resolve_target_kp(progress: LearningProgress, kp_id: str | None = None) -> KnowledgePoint:
    if kp_id:
        kp, _, _ = find_knowledge_point(progress, kp_id)
        if kp is None:
            raise KeyError(f"Knowledge point {kp_id!r} not found")
        if progress.tutor_config.strict_dag_unlock and not is_kp_unlocked(progress, kp):
            raise ValueError(f"节点「{kp.name}」前置依赖尚未掌握，暂未解锁。")
        return kp
    step = next_objective(progress)
    if not step.knowledge_point_id:
        raise ValueError("当前学习路径没有可考核的知识点。")
    kp, _, _ = find_knowledge_point(progress, step.knowledge_point_id)
    if kp is None:
        raise ValueError("无法定位当前知识点。")
    return kp


def _normalize_exam_questions(raw: Any, *, skill_kind: str) -> list[dict[str, str]]:
    questions_raw = raw.get("questions") if isinstance(raw, dict) else None
    if not isinstance(questions_raw, list) or not questions_raw:
        raise ValueError("独立考官未返回有效题目列表。")
    default_types = ["复述", "产出" if skill_kind == "skill" else "迁移", "辨析"]
    normalized: list[dict[str, str]] = []
    for idx, item in enumerate(questions_raw[:3]):
        if not isinstance(item, dict):
            continue
        q_text = str(item.get("q") or item.get("question") or "").strip()
        if not q_text:
            continue
        q_type = str(item.get("type") or "").strip() or (
            default_types[idx] if idx < len(default_types) else "迁移"
        )
        normalized.append({"type": q_type, "q": q_text})
    if len(normalized) != 3:
        raise ValueError(
            f"独立考官必须返回恰好 3 道有效考题，实际返回 {len(normalized)} 道。"
        )
    return normalized


async def generate_exam(
    store: Any,
    path_id: str,
    *,
    kp_id: str | None = None,
    session_id: str = "",
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Generate (or resume an existing open) 3-question independent exam."""
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    kp = _resolve_target_kp(progress, kp_id)

    existing = await asyncio.to_thread(store.get_open_tutor_exam, path_id, kp.id)
    if existing is not None:
        return existing

    transcript_text = await extract_path_transcript(store, path_id, session_id=session_id)
    topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
    material_snippets: list[str] = []
    if topic is not None:
        for src in topic.sources:
            if src.kind.value != "goal" and src.excerpt.strip():
                material_snippets.append(f"[{src.label}]\n{src.excerpt.strip()[:2500]}")

    llm_cfg, judge_label = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    if on_stage is not None:
        maybe = on_stage("llm_exam")
        if asyncio.iscoroutine(maybe):
            await maybe
    prompt_key = "exam_skill" if kp.skill_kind == "skill" else "exam_concept"
    user_payload = (
        f"节点：{kp.name}\n"
        + (f"核心机制/范围：{kp.brief}\n" if kp.brief else "")
        + (
            "\n=== 课程材料参考 ===\n" + "\n\n".join(material_snippets[:3]) + "\n"
            if material_snippets
            else ""
        )
        + f"\n=== 教学 transcript ===\n{transcript_text or '（学习者尚未多轮对话，直接基于节点机制出题）'}"
    )
    system_prompt = tutor_prompt(prompt_key, language)
    last_err: Exception | None = None
    questions: list[dict[str, str]] = []
    for attempt in range(2):
        prompt_text = user_payload
        if attempt > 0:
            prompt_text += (
                "\n\n[重要要求] 上次生成题数不足 3 题，请严格返回恰好 3 道非空考题"
                "（Q1 复述 / Q2 迁移或产出 / Q3 辨析）。"
            )
        raw = await complete_tutor_json(
            llm_cfg,
            system=system_prompt,
            user_content=prompt_text,
            temperature=0.6,
            max_tokens=2000,
        )
        try:
            questions = _normalize_exam_questions(raw, skill_kind=kp.skill_kind)
            break
        except ValueError as exc:
            last_err = exc
    if len(questions) != 3:
        raise last_err or ValueError("独立考官未能生成恰好 3 道有效考题。")
    if on_stage is not None:
        maybe = on_stage("save_exam")
        if asyncio.iscoroutine(maybe):
            await maybe
    exam = await asyncio.to_thread(
        store.create_tutor_exam,
        path_id,
        kp.id,
        questions,
        session_id=session_id,
        judge_label=judge_label,
        job_id=job_id,
    )
    return {
        **exam,
        "kp_name": kp.name,
        "skill_kind": kp.skill_kind,
        "threshold": progress.tutor_config.gate_threshold,
        "floor": progress.tutor_config.dim_floor,
    }


def _build_grade_user_content(
    *,
    kp: KnowledgePoint,
    questions: list[dict[str, Any]],
    formatted_answers: str,
    transcript_tail: str,
    attachments: list[dict[str, Any]],
) -> str | list[dict[str, Any]]:
    exam_text = "\n\n".join(
        f"Q{idx + 1}({q.get('type', '')}) {q.get('q', '')}" for idx, q in enumerate(questions)
    )
    text_parts = [
        f"节点：{kp.name}",
        f"范围：{kp.brief or kp.name}",
        f"\n=== 考题 ===\n{exam_text}",
        f"\n=== 学习者的答案 ===\n{formatted_answers}",
    ]
    image_blocks: list[dict[str, Any]] = []
    if attachments:
        names: list[str] = []
        for att in attachments:
            name = str(att.get("filename") or att.get("name") or "attachment")
            names.append(name)
            att_text = str(att.get("text") or "").strip()
            if att_text:
                text_parts.append(f"\n=== 产出附件文本：{name} ===\n{att_text[:6000]}")
            mime = str(att.get("mime_type") or att.get("mime") or "")
            b64 = str(att.get("base64") or "").strip()
            if b64 and mime.startswith("image/"):
                url = b64 if b64.startswith("data:") else f"data:{mime};base64,{b64}"
                image_blocks.append({"type": "image_url", "image_url": {"url": url}})
        text_parts.append(f"\n=== 随附产出物 ===\n共 {len(names)} 份：{'、'.join(names)}")

    text_parts.append(f"\n=== 教学 transcript（用于辨别是否纯复述）===\n{transcript_tail or '（无）'}")
    full_text = "\n".join(text_parts)
    if not image_blocks:
        return full_text
    return [{"type": "text", "text": full_text}, *image_blocks]


async def grade_exam(
    store: Any,
    path_id: str,
    exam_id: str,
    *,
    answers: list[str],
    attachments: list[dict[str, Any]] | None = None,
    session_id: str = "",
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Grade a 3-question exam with the independent grader and apply the pure gate."""
    exam = await asyncio.to_thread(store.get_tutor_exam, exam_id)
    if exam is None or exam["path_id"] != path_id:
        raise KeyError(f"Exam {exam_id!r} not found")
    if exam["status"] == "graded":
        progress = await asyncio.to_thread(store.load, path_id)
        return {
            **exam,
            "escalate": bool(
                not exam["passed"]
                and progress is not None
                and (progress.tutor_nodes.get(exam["kp_id"]) or TutorNodeState()).attempts >= 3
            ),
            "next": next_objective(progress).to_dict() if progress else None,
        }

    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    kp, _, _ = find_knowledge_point(progress, exam["kp_id"])
    if kp is None:
        raise KeyError(f"Knowledge point {exam['kp_id']!r} not found")

    cleaned_answers = [str(a or "").strip() for a in answers]
    formatted_answers = "\n\n".join(
        f"Q{idx + 1}：{ans or '（没答）'}" for idx, ans in enumerate(cleaned_answers)
    )
    transcript_tail = await extract_path_transcript(
        store, path_id, session_id=session_id or exam["session_id"], max_chars=8_000
    )

    llm_cfg, judge_label = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    grade_sys = tutor_prompt("grade", language)
    if kp.skill_kind == "skill":
        grade_sys = f"{grade_sys}\n\n{tutor_prompt('grade_skill_note', language)}"

    if on_stage is not None:
        maybe = on_stage("llm_grade")
        if asyncio.iscoroutine(maybe):
            await maybe
    user_content = _build_grade_user_content(
        kp=kp,
        questions=exam["questions"],
        formatted_answers=formatted_answers,
        transcript_tail=transcript_tail,
        attachments=attachments or [],
    )
    raw = await complete_tutor_json(
        llm_cfg,
        system=grade_sys,
        user_content=user_content,
        temperature=0.2,
        max_tokens=1800,
    )
    dims_raw = raw.get("dims")
    if not isinstance(dims_raw, dict):
        raise ValueError("独立考官判分返回缺少 dims 四维分数。")

    prev_attempts = (progress.tutor_nodes.get(kp.id) or TutorNodeState()).attempts
    new_attempts = prev_attempts + 1
    gate_result = evaluate_four_dim_gate(
        dims_raw,
        threshold=progress.tutor_config.gate_threshold,
        floor=progress.tutor_config.dim_floor,
        attempts=new_attempts,
    )
    gaps = [str(g).strip() for g in (raw.get("gaps") or []) if str(g).strip()][:6]
    strengths = [str(s).strip() for s in (raw.get("strengths") or []) if str(s).strip()][:6]
    evidence = str(raw.get("evidence") or "").strip()[:1000]

    scheduler = await asyncio.to_thread(scheduler_for_path, store, path_id)

    evidence_id = f"ev_{exam_id}"

    def _commit(tx: Any) -> dict[str, Any]:
        if job_id and tx.is_job_cancelled(job_id):
            from deeptutor.learning.storage import JobCancelledError

            raise JobCancelledError(f"Job {job_id} was cancelled before committing exam grade")
        already = any(ev.evidence_id == evidence_id for ev in tx.progress.learning_evidence)
        if already:
            node_state = tx.progress.tutor_nodes.get(kp.id) or TutorNodeState()
            tx.update_tutor_exam_grade(
                exam_id,
                answers=cleaned_answers,
                attachments=attachments or [],
                dims=gate_result["dims"],
                score=gate_result["score"],
                passed=gate_result["passed"],
                gaps=[] if gate_result["passed"] else gaps,
                strengths=strengths,
                evidence=evidence,
                weakest=gate_result["weakest"],
                reason=gate_result["reason"],
                judge_label=judge_label,
                job_id=job_id,
            )
            return {
                "attempts": node_state.attempts,
                "next": next_objective(tx.progress).to_dict(),
                "skipped_duplicate": True,
            }
        node_state = tx.progress.tutor_nodes.setdefault(kp.id, TutorNodeState())
        node_state.attempts += 1
        node_state.latest_score = gate_result["score"]
        node_state.latest_dims = gate_result["dims"]
        if gate_result["passed"]:
            node_state.passed = True
            node_state.active_gaps = []
            if node_state.passed_at_turn is None:
                node_state.passed_at_turn = node_state.turns
            tx.progress.mastery_levels[kp.id] = round(gate_result["score"] / 100.0, 3)
            tx.progress.qualitative_mastery[kp.id] = True
            if tx.progress.focused_kp_id == kp.id:
                tx.progress.focused_kp_id = ""
            ev = LearningEvidence(
                evidence_id=evidence_id,
                question_id=exam_id,
                knowledge_point_id=kp.id,
                source="mastery_path",
                assessment_type="quiz",
                result="correct",
                quality=round(gate_result["score"] / 100.0, 3),
                learner_answer=formatted_answers[:1000],
                feedback=gate_result["reason"],
                session_id=session_id or exam["session_id"],
            )
            tx.progress.learning_evidence.append(ev)
            state = tx.progress.repetition_states.get(kp.id)
            if state is None:
                state = scheduler.get_initial_state(
                    kp.type, desired_retention=tx.progress.desired_retention
                )
            else:
                state = scheduler.schedule_review(state, kp.type, ev)
            tx.progress.repetition_states[kp.id] = state
            tx.progress.review_queue = scheduler.build_review_queue(tx.progress)
        else:
            node_state.active_gaps = gaps
            tx.progress.mastery_levels[kp.id] = round(gate_result["score"] / 100.0, 3)

        tx.touch()
        tx.emit(
            "tutor.exam_graded",
            {
                "exam_id": exam_id,
                "kp_id": kp.id,
                "score": gate_result["score"],
                "passed": gate_result["passed"],
                "attempts": node_state.attempts,
            },
            session_id=session_id or exam["session_id"],
        )
        tx.update_tutor_exam_grade(
            exam_id,
            answers=cleaned_answers,
            attachments=attachments or [],
            dims=gate_result["dims"],
            score=gate_result["score"],
            passed=gate_result["passed"],
            gaps=[] if gate_result["passed"] else gaps,
            strengths=strengths,
            evidence=evidence,
            weakest=gate_result["weakest"],
            reason=gate_result["reason"],
            judge_label=judge_label,
            job_id=job_id,
        )
        return {
            "attempts": node_state.attempts,
            "next": next_objective(tx.progress).to_dict(),
        }

    updated_progress, commit_meta = await asyncio.to_thread(store.mutate, path_id, _commit)
    graded_exam = await asyncio.to_thread(store.get_tutor_exam, exam_id)

    if not commit_meta.get("skipped_duplicate"):
        if not gate_result["passed"]:
            for gap in gaps[:3]:
                await asyncio.to_thread(
                    store.add_archive_entry,
                    entry_type="mistake",
                    note=gap,
                    evidence=evidence,
                    path_id=path_id,
                    kp_id=kp.id,
                    job_id=job_id,
                )
        else:
            await asyncio.to_thread(recheck_kp_mistakes, store, path_id, kp.id, passed=True)
            # Generate summary & personalized study note concurrently; failures never block unlock.
            await asyncio.gather(
                generate_node_summary(
                    store,
                    path_id,
                    kp.id,
                    transcript_text=transcript_tail,
                    language=language,
                    job_id=job_id,
                ),
                generate_node_note(
                    store,
                    path_id,
                    kp.id,
                    transcript_text=transcript_tail,
                    language=language,
                    job_id=job_id,
                ),
                return_exceptions=True,
            )
        refreshed = await asyncio.to_thread(store.load, path_id)
        if refreshed is not None:
            updated_progress = refreshed

    return {
        **(graded_exam or exam),
        "kp_name": kp.name,
        "skill_kind": kp.skill_kind,
        "threshold": updated_progress.tutor_config.gate_threshold,
        "floor": updated_progress.tutor_config.dim_floor,
        "attempts": commit_meta["attempts"],
        "escalate": gate_result["escalate"],
        "next": next_objective(updated_progress).to_dict(),
    }


def format_unconsumed_exam_record(store: Any, path_id: str, kp_id: str) -> tuple[str, str]:
    """Return ``(exam_id, context_block)`` ONLY for a graded, unconsumed exam."""
    exam = store.get_unconsumed_graded_tutor_exam(path_id, kp_id)
    if exam is None:
        return ("", "")
    q_text = "\n".join(
        f"Q{idx + 1}({q.get('type', '')}): {q.get('q', '')}"
        for idx, q in enumerate(exam.get("questions") or [])
    )
    a_text = "\n".join(
        f"Q{idx + 1}: {ans or '（未答）'}"
        for idx, ans in enumerate(exam.get("answers") or [])
    )
    dims = "、".join(f"{k} {v}" for k, v in (exam.get("dims") or {}).items())
    gaps = exam.get("gaps") or []
    status_label = "通过" if exam.get("passed") else "未通过"
    lines = [
        "## 刚才的考核记录（独立考官出题、判分，不是你和学习者的对话）",
        "学习者刚交完一次考核。这一轮接着它讲：重点针对失分点换角度重教，别重复他已经答对的部分。",
        f"### 考题\n{q_text}",
        f"### 学习者作答\n{a_text}",
        f"### 判分结果\n{status_label}，均分 {exam.get('score')} 分（{dims}）\n{exam.get('reason', '')}",
    ]
    if gaps:
        lines.append("差在：" + "；".join(gaps))
    return (exam["exam_id"], "\n\n".join(lines))


__all__ = [
    "extract_path_transcript",
    "format_unconsumed_exam_record",
    "generate_exam",
    "grade_exam",
]
