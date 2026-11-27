"""Interleaved spaced review & cross-node synthesis evaluation."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time
from typing import Any, TypeVar

from deeptutor.learning.models import LearningEvidence, TutorNodeState
from deeptutor.learning.policy import find_knowledge_point, is_mastered, path_display_name
from deeptutor.learning.review_strategy import scheduler_for_path, scheduler_for_progress
from deeptutor.learning.tutor_gate import clamp_score
from deeptutor.learning.tutor_llm import complete_tutor_json, resolve_tutor_llm
from deeptutor.learning.tutor_notes import format_summary_text
from deeptutor.learning.tutor_profile import recheck_kp_mistakes
from deeptutor.learning.tutor_prompts import tutor_prompt

logger = logging.getLogger(__name__)
_T = TypeVar("_T")


def interleave_by_key(items: list[_T], key_fn: Callable[[_T], str]) -> list[_T]:
    """Deterministic round-robin interleaving (largest lane first, never random)."""
    if len(items) < 2:
        return list(items)
    groups: dict[str, list[_T]] = {}
    for item in items:
        k = str(key_fn(item))
        groups.setdefault(k, []).append(item)
    lanes = sorted(groups.values(), key=len, reverse=True)
    out: list[_T] = []
    max_len = max(len(lane) for lane in lanes)
    for idx in range(max_len):
        for lane in lanes:
            if idx < len(lane):
                out.append(lane[idx])
    return out


def pair_key(ref_a: tuple[str, str], ref_b: tuple[str, str]) -> str:
    """Order-independent key for a pair of ``(path_id, kp_id)`` tuples."""
    a = f"{ref_a[0]}::{ref_a[1]}"
    b = f"{ref_b[0]}::{ref_b[1]}"
    return f"{a}|{b}" if a < b else f"{b}|{a}"


def pick_cross_pair(
    candidates: list[dict[str, Any]],
    done_keys: set[str],
    *,
    min_review_count: int = 1,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Pick two mastered nodes that have been reviewed before (prefer cross-path pairs)."""
    eligible = [c for c in candidates if int(c.get("review_count") or 0) >= min_review_count]
    if len(eligible) < 2:
        return None
    ordered = sorted(
        eligible,
        key=lambda c: (-int(c.get("review_count") or 0), float(c.get("due_at") or 0.0), c["path_id"], c["kp_id"]),
    )
    fallback: tuple[dict[str, Any], dict[str, Any]] | None = None
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            a, b = ordered[i], ordered[j]
            key = pair_key((a["path_id"], a["kp_id"]), (b["path_id"], b["kp_id"]))
            if key in done_keys:
                continue
            if a["path_id"] != b["path_id"]:
                return (a, b)
            if fallback is None:
                fallback = (a, b)
    return fallback


def settle_cross_scores(raw_a: Any, raw_b: Any, bridged: bool) -> tuple[int, int]:
    """Enforce hard bridge ceiling: unbridged answers cap BOTH sides at 70."""
    a = clamp_score(raw_a)
    b = clamp_score(raw_b)
    if not bridged:
        return (min(a, 70), min(b, 70))
    return (a, b)


def _collect_candidates_and_due(store: Any, *, now: float | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    moment = time.time() if now is None else now
    snapshots = store.list_topic_snapshots(status="active")
    due_items: list[dict[str, Any]] = []
    cross_candidates: list[dict[str, Any]] = []

    for progress, _topic, _sc, _ai in snapshots:
        path_id = progress.book_id
        path_name = path_display_name(progress)
        scheduler = scheduler_for_progress(progress)
        queue = scheduler.build_review_queue(progress, now=moment)
        queue_by_kp = {task.knowledge_point_id: task for task in queue}

        for mod in progress.modules:
            for kp in mod.knowledge_points:
                if not is_mastered(progress, kp):
                    continue
                rep = progress.repetition_states.get(kp.id)
                task = queue_by_kp.get(kp.id)
                due_at = float(task.due_at if task else (rep.next_review_at if rep else moment))
                review_count = int(rep.review_count if rep else 0)
                if task is not None and due_at <= moment:
                    due_items.append(
                        {
                            "path_id": path_id,
                            "path_name": path_name,
                            "kp_id": kp.id,
                            "kp_name": kp.name,
                            "kp_brief": kp.brief,
                            "kp_type": kp.type.value,
                            "due_at": due_at,
                            "forgetting_risk": round(float(task.forgetting_risk), 3),
                            "review_count": review_count,
                            "reason": task.reason,
                        }
                    )
                cross_candidates.append(
                    {
                        "path_id": path_id,
                        "path_name": path_name,
                        "kp_id": kp.id,
                        "kp_name": kp.name,
                        "kp_brief": kp.brief,
                        "kp_type": kp.type.value,
                        "review_count": review_count,
                        "due_at": due_at,
                    }
                )
    return due_items, cross_candidates


def _done_pair_keys(store: Any) -> set[str]:
    done_rows = store.list_cross_reviews(limit=500)
    keys: set[str] = set()
    for row in done_rows:
        refs = row.get("kp_refs") or []
        if len(refs) == 2:
            a, b = refs[0], refs[1]
            keys.add(pair_key((a["path_id"], a["kp_id"]), (b["path_id"], b["kp_id"])))
    return keys


def _public_cross_row(store: Any, row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    refs = row.get("kp_refs") or []
    nodes: list[dict[str, str]] = []
    for ref in refs:
        p = store.load(ref["path_id"])
        if p is None:
            continue
        kp, _, _ = find_knowledge_point(p, ref["kp_id"])
        if kp is None:
            continue
        nodes.append(
            {
                "path_id": ref["path_id"],
                "path_name": path_display_name(p),
                "kp_id": kp.id,
                "kp_name": kp.name,
            }
        )
    if len(nodes) != 2:
        if row["status"] == "open":
            store.delete_cross_review(row["cross_id"])
        return None
    return {
        "cross_id": row["cross_id"],
        "question": row["question"],
        "status": row["status"],
        "answer": row.get("answer", ""),
        "result": row.get("result") or {},
        "nodes": nodes if row["status"] == "done" else [],  # hide node titles during open exam!
        "created_at": row["created_at"],
        "graded_at": row.get("graded_at"),
    }


def build_interleaved_review_queue(store: Any, *, now: float | None = None) -> dict[str, Any]:
    """Return path-interleaved due reviews + open/eligible cross-review status."""
    due_items, cross_candidates = _collect_candidates_and_due(store, now=now)
    interleaved = interleave_by_key(due_items, lambda item: item["path_id"])
    open_raw = store.get_open_cross_review()
    open_cross = _public_cross_row(store, open_raw)
    done_keys = _done_pair_keys(store)
    pair = pick_cross_pair(cross_candidates, done_keys, min_review_count=1)
    # Fallback: allow newly mastered pairs only when learner has >=2 mastered nodes across/within paths
    fallback_pair = pair or pick_cross_pair(cross_candidates, done_keys, min_review_count=0)
    return {
        "due_items": interleaved,
        "due_count": len(interleaved),
        "open_cross": open_cross,
        "cross_ready": bool(open_cross or pair is not None),
        "cross_fallback_ready": bool(open_cross or fallback_pair is not None),
        "mastered_count": len(cross_candidates),
    }


async def start_single_transfer_review(
    store: Any,
    path_id: str,
    kp_id: str,
    *,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Generate 1 concrete transfer review question for a mastered KP."""
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    kp, _, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        raise KeyError(f"Knowledge point {kp_id!r} not found")
    node_state = progress.tutor_nodes.get(kp_id) or TutorNodeState()
    sum_text = format_summary_text(node_state.summary)
    llm_cfg, _ = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    if on_stage is not None:
        maybe = on_stage("llm_review_start")
        if asyncio.iscoroutine(maybe):
            await maybe
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("review_exam", language),
        user_content=(
            f"课程：{path_display_name(progress)}\n节点：{kp.name}\n范围：{kp.brief or kp.name}\n\n"
            f"当初学过什么：\n{sum_text or '（按节点名称和范围出迁移题）'}"
        ),
        temperature=0.7,
        max_tokens=900,
    )
    q = str(raw.get("q") or raw.get("question") or "").strip()
    if not q:
        raise ValueError("复习出题失败：没有有效题干。")
    return {
        "path_id": path_id,
        "path_name": path_display_name(progress),
        "kp_id": kp.id,
        "kp_name": kp.name,
        "q": q,
    }


async def submit_single_transfer_review(
    store: Any,
    path_id: str,
    kp_id: str,
    *,
    question: str,
    answer: str,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Grade a single transfer review answer and update SRS + archive."""
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    kp, _, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        raise KeyError(f"Knowledge point {kp_id!r} not found")
    node_state = progress.tutor_nodes.get(kp_id) or TutorNodeState()
    sum_text = format_summary_text(node_state.summary)

    archive_rows = await asyncio.to_thread(
        store.list_archive_entries, include_resolved=True, include_disabled=False
    )
    prior_mistakes = [
        r["note"]
        for r in archive_rows
        if r.get("path_id") == path_id and r.get("kp_id") == kp_id and r.get("type") == "mistake"
    ][:4]

    llm_cfg, _ = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    if on_stage is not None:
        maybe = on_stage("llm_review_grade")
        if asyncio.iscoroutine(maybe):
            await maybe
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("review_grade", language),
        user_content=(
            f"节点：{kp.name}\n目标能力：{kp.brief or kp.name}\n当初学过什么：{sum_text}\n"
            f"既有误区：{'；'.join(prior_mistakes) or '（无）'}\n"
            f"复习题：{question}\n学习者回答：{answer}"
        ),
        temperature=0.2,
        max_tokens=1000,
    )
    score = clamp_score(raw.get("score"))
    passed = score >= 70
    feedback = str(raw.get("feedback") or "").strip()
    recall = str(raw.get("recall") or "").strip()
    evidence = str(raw.get("evidence") or "").strip()

    scheduler = await asyncio.to_thread(scheduler_for_path, store, path_id)

    def _record(tx: Any) -> float | None:
        from deeptutor.learning.storage import JobCancelledError

        if job_id and tx.is_job_cancelled(job_id):
            raise JobCancelledError(f"Job {job_id} was cancelled before review commit")
        ev = LearningEvidence(
            evidence_id=f"rev_{int(time.time() * 1000)}",
            knowledge_point_id=kp.id,
            source="mastery_path",
            assessment_type="review",
            result="correct" if passed else "incorrect",
            quality=round(score / 100.0, 3),
            learner_answer=answer[:800],
            feedback=feedback,
        )
        tx.progress.learning_evidence.append(ev)
        state = tx.progress.repetition_states.get(kp.id) or scheduler.get_initial_state(
            kp.type, desired_retention=tx.progress.desired_retention
        )
        new_state = scheduler.schedule_review(state, kp.type, ev)
        tx.progress.repetition_states[kp.id] = new_state
        tx.progress.review_queue = scheduler.build_review_queue(tx.progress)
        tx.touch()
        tx.emit("tutor.review_submitted", {"kp_id": kp.id, "score": score, "passed": passed})
        return new_state.next_review_at

    _, next_due = await asyncio.to_thread(store.mutate, path_id, _record)
    await asyncio.to_thread(recheck_kp_mistakes, store, path_id, kp_id, passed=passed)
    if not passed and feedback:
        await asyncio.to_thread(
            store.add_archive_entry,
            entry_type="mistake",
            note=f"[复习遗忘] {feedback}"[:200],
            evidence=evidence or answer[:300],
            path_id=path_id,
            kp_id=kp.id,
            job_id=job_id,
        )

    return {
        "path_id": path_id,
        "kp_id": kp_id,
        "kp_name": kp.name,
        "score": score,
        "passed": passed,
        "feedback": feedback,
        "recall": recall,
        "evidence": evidence,
        "next_review_at": next_due,
    }


async def start_cross_review(
    store: Any,
    *,
    allow_unreviewed: bool = True,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Create or resume an open cross-node synthesis question."""
    existing = await asyncio.to_thread(store.get_open_cross_review)
    public_existing = await asyncio.to_thread(_public_cross_row, store, existing)
    if public_existing is not None:
        return public_existing

    _, candidates = await asyncio.to_thread(_collect_candidates_and_due, store)
    done_keys = await asyncio.to_thread(_done_pair_keys, store)
    pair = pick_cross_pair(candidates, done_keys, min_review_count=1)
    if pair is None and allow_unreviewed:
        pair = pick_cross_pair(candidates, done_keys, min_review_count=0)
    if pair is None:
        raise ValueError("目前还没有足够的可配对已掌握节点（至少需要 2 个未组合过的已掌握节点）。")

    a, b = pair
    prog_a = await asyncio.to_thread(store.load, a["path_id"])
    prog_b = await asyncio.to_thread(store.load, b["path_id"])
    sum_a = format_summary_text((prog_a.tutor_nodes.get(a["kp_id"]) if prog_a else None) and prog_a.tutor_nodes[a["kp_id"]].summary) if prog_a else ""
    sum_b = format_summary_text((prog_b.tutor_nodes.get(b["kp_id"]) if prog_b else None) and prog_b.tutor_nodes[b["kp_id"]].summary) if prog_b else ""

    llm_cfg, _ = resolve_tutor_llm(
        prog_a.tutor_config.grader_llm if prog_a else None, prefer_task=True
    )
    if on_stage is not None:
        maybe = on_stage("llm_cross_create")
        if asyncio.iscoroutine(maybe):
            await maybe
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("cross_exam", language),
        user_content=(
            f"机制 A（来自「{a['path_name']}」）：{a['kp_name']}\n范围：{a['kp_brief'] or a['kp_name']}\n{sum_a}\n\n"
            f"机制 B（来自「{b['path_name']}」）：{b['kp_name']}\n范围：{b['kp_brief'] or b['kp_name']}\n{sum_b}"
        ),
        temperature=0.7,
        max_tokens=1200,
    )
    q = str(raw.get("q") or raw.get("question") or "").strip()
    bridge = str(raw.get("bridge") or "").strip()
    if not q:
        raise ValueError("综合题出题失败：题干为空。")

    created = await asyncio.to_thread(
        store.create_cross_review,
        kp_refs=[
            {"path_id": a["path_id"], "kp_id": a["kp_id"]},
            {"path_id": b["path_id"], "kp_id": b["kp_id"]},
        ],
        question=q,
        bridge_hint=bridge,
        job_id=job_id,
    )
    return (await asyncio.to_thread(_public_cross_row, store, created)) or created


async def submit_cross_review(
    store: Any,
    cross_id: str,
    *,
    answer: str,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Grade a cross-node synthesis answer with dual split scores and hard bridge cap."""
    row = await asyncio.to_thread(store.get_cross_review, cross_id)
    if row is None:
        raise KeyError(f"Cross review {cross_id!r} not found")
    if row["status"] == "done":
        return (await asyncio.to_thread(_public_cross_row, store, row)) or row

    refs = row.get("kp_refs") or []
    if len(refs) != 2:
        raise ValueError("综合题引用的节点配置无效。")
    ref_a, ref_b = refs[0], refs[1]
    prog_a = await asyncio.to_thread(store.load, ref_a["path_id"])
    prog_b = await asyncio.to_thread(store.load, ref_b["path_id"])
    if prog_a is None or prog_b is None:
        raise ValueError("这道综合题关联的部分课程已被删除。")
    kp_a, _, _ = find_knowledge_point(prog_a, ref_a["kp_id"])
    kp_b, _, _ = find_knowledge_point(prog_b, ref_b["kp_id"])
    if kp_a is None or kp_b is None:
        raise ValueError("这道综合题关联的部分知识点已不存在。")

    sum_a = format_summary_text((prog_a.tutor_nodes.get(kp_a.id) or TutorNodeState()).summary)
    sum_b = format_summary_text((prog_b.tutor_nodes.get(kp_b.id) or TutorNodeState()).summary)

    llm_cfg, _ = resolve_tutor_llm(prog_a.tutor_config.grader_llm, prefer_task=True)
    if on_stage is not None:
        maybe = on_stage("llm_cross_grade")
        if asyncio.iscoroutine(maybe):
            await maybe
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("cross_grade", language),
        user_content=(
            f"机制 A：{kp_a.name}（{kp_a.brief or kp_a.name}）\n{sum_a}\n\n"
            f"机制 B：{kp_b.name}（{kp_b.brief or kp_b.name}）\n{sum_b}\n\n"
            f"预设桥接点：{row.get('bridge_hint', '')}\n"
            f"综合题：{row.get('question', '')}\n"
            f"学习者作答：{answer}"
        ),
        temperature=0.2,
        max_tokens=1400,
    )
    scores_raw = raw.get("scores") if isinstance(raw.get("scores"), dict) else {}
    bridged = bool(raw.get("bridged"))
    score_a, score_b = settle_cross_scores(scores_raw.get("a"), scores_raw.get("b"), bridged)
    feedback = str(raw.get("feedback") or "").strip()
    recall = str(raw.get("recall") or "").strip()

    async def _update_one(path_id: str, kp: Any, score: int) -> float | None:
        passed = score >= 70
        scheduler = await asyncio.to_thread(scheduler_for_path, store, path_id)

        def _mut(tx: Any) -> float | None:
            from deeptutor.learning.storage import JobCancelledError

            evidence_id = f"xrev_{cross_id}_{kp.id}"
            if job_id and tx.is_job_cancelled(job_id):
                raise JobCancelledError(f"Job {job_id} was cancelled before cross review commit")
            if any(ev.evidence_id == evidence_id for ev in tx.progress.learning_evidence):
                return tx.progress.repetition_states.get(kp.id).next_review_at if tx.progress.repetition_states.get(kp.id) else None
            ev = LearningEvidence(
                evidence_id=evidence_id,
                question_id=cross_id,
                knowledge_point_id=kp.id,
                source="mastery_path",
                assessment_type="review",
                result="correct" if passed else "incorrect",
                quality=round(score / 100.0, 3),
                learner_answer=answer[:800],
                feedback=feedback,
            )
            tx.progress.learning_evidence.append(ev)
            state = tx.progress.repetition_states.get(kp.id) or scheduler.get_initial_state(
                kp.type, desired_retention=tx.progress.desired_retention
            )
            new_state = scheduler.schedule_review(state, kp.type, ev)
            tx.progress.repetition_states[kp.id] = new_state
            tx.progress.review_queue = scheduler.build_review_queue(tx.progress)
            tx.touch()
            return new_state.next_review_at

        _, due_at = await asyncio.to_thread(store.mutate, path_id, _mut)
        await asyncio.to_thread(recheck_kp_mistakes, store, path_id, kp.id, passed=passed)
        if not passed:
            await asyncio.to_thread(
                store.add_archive_entry,
                entry_type="mistake",
                note=f"[综合复习-{kp.name}] {feedback or '该机制在跨场景下未准确调用'}"[:200],
                evidence=answer[:300],
                path_id=path_id,
                kp_id=kp.id,
                job_id=job_id,
            )
        return due_at

    due_a = await _update_one(ref_a["path_id"], kp_a, score_a)
    due_b = await _update_one(ref_b["path_id"], kp_b, score_b)
    if not bridged:
        await asyncio.to_thread(
            store.add_archive_entry,
            entry_type="gap",
            note=f"单独会「{kp_a.name}」与「{kp_b.name}」，但尚未能把两者桥接起来解决同一问题",
            evidence=answer[:300],
            path_id=ref_a["path_id"],
            kp_id=kp_a.id,
            job_id=job_id,
        )

    result_payload = {
        "scores": {"a": score_a, "b": score_b},
        "bridged": bridged,
        "feedback": feedback,
        "recall": recall,
        "due_a": due_a,
        "due_b": due_b,
        "node_a": {"path_id": ref_a["path_id"], "kp_id": kp_a.id, "kp_name": kp_a.name, "score": score_a, "next_review_at": due_a},
        "node_b": {"path_id": ref_b["path_id"], "kp_id": kp_b.id, "kp_name": kp_b.name, "score": score_b, "next_review_at": due_b},
    }
    finished = await asyncio.to_thread(
        store.finish_cross_review,
        cross_id,
        answer=answer,
        result=result_payload,
        job_id=job_id,
    )
    return (await asyncio.to_thread(_public_cross_row, store, finished)) or finished


__all__ = [
    "build_interleaved_review_queue",
    "interleave_by_key",
    "pair_key",
    "pick_cross_pair",
    "settle_cross_scores",
    "start_cross_review",
    "start_single_transfer_review",
    "submit_cross_review",
    "submit_single_transfer_review",
]
