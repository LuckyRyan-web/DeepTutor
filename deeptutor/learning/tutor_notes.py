"""Node summary & personalized "where you got stuck" note generator."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from deeptutor.learning.policy import find_knowledge_point, is_mastered
from deeptutor.learning.tutor_llm import complete_tutor_json, resolve_tutor_llm
from deeptutor.learning.tutor_prompts import tutor_prompt

logger = logging.getLogger(__name__)


def empty_node_summary() -> dict[str, Any]:
    return {
        "taught": [],
        "questions": [],
        "mistakes": [],
        "strengths": [],
        "notes": [],
    }


def normalize_node_summary(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return empty_node_summary()
    mistakes: list[dict[str, str]] = []
    for item in raw.get("mistakes") or []:
        if isinstance(item, dict):
            point = str(item.get("point") or "").strip()
            fix = str(item.get("fix") or "").strip()
            if point or fix:
                mistakes.append({"point": point, "fix": fix})
    return {
        "taught": [str(x).strip() for x in (raw.get("taught") or []) if str(x).strip()][:8],
        "questions": [str(x).strip() for x in (raw.get("questions") or []) if str(x).strip()][:8],
        "mistakes": mistakes[:6],
        "strengths": [str(x).strip() for x in (raw.get("strengths") or []) if str(x).strip()][:6],
        "notes": [str(x).strip() for x in (raw.get("notes") or []) if str(x).strip()][:6],
    }


def format_summary_text(summary: dict[str, Any] | None) -> str:
    if not isinstance(summary, dict):
        return ""
    parts: list[str] = []
    if summary.get("taught"):
        parts.append("讲过：" + "；".join(summary["taught"]))
    if summary.get("mistakes"):
        mistakes = "；".join(
            f"{m.get('point', '')}（扭正：{m.get('fix', '')}）"
            for m in summary["mistakes"]
            if isinstance(m, dict)
        )
        if mistakes:
            parts.append("卡过并扭正：" + mistakes)
    if summary.get("strengths"):
        parts.append("掌握较稳：" + "；".join(summary["strengths"]))
    if summary.get("notes"):
        parts.append("管用的讲法：" + "；".join(summary["notes"]))
    return "\n".join(parts)


def normalize_tutor_note(
    raw: Any,
    *,
    fallback_title: str = "",
    allow_misconception: bool = True,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Note response is not a JSON object")
    headline = str(raw.get("headline") or fallback_title).strip()[:120]
    points: list[dict[str, str]] = []
    for item in raw.get("points") or []:
        if isinstance(item, dict):
            title = str(item.get("t") or item.get("title") or "").strip()
            detail = str(item.get("d") or item.get("detail") or "").strip()
            if title or detail:
                points.append({"t": title or "要点", "d": detail})
    diagram_raw = raw.get("diagram")
    diagram = str(diagram_raw).strip() if isinstance(diagram_raw, str) and diagram_raw.strip() else None

    misconception_raw = raw.get("misconception") if allow_misconception else None
    misconception: dict[str, str] | None = None
    if allow_misconception and isinstance(misconception_raw, dict):
        had = str(misconception_raw.get("had") or "").strip()
        why = str(misconception_raw.get("why") or "").strip()
        fix = str(misconception_raw.get("fix") or "").strip()
        if had and (why or fix):
            misconception = {"had": had, "why": why, "fix": fix}

    boundary = [
        str(b).strip()
        for b in (raw.get("boundary") or [])
        if str(b).strip()
    ][:5]
    recall = str(raw.get("recall") or "").strip()
    if not headline or not points:
        raise ValueError("Generated note lacked headline or points")
    return {
        "headline": headline,
        "points": points[:6],
        "diagram": diagram,
        "misconception": misconception,
        "boundary": boundary,
        "recall": recall,
    }


async def generate_node_summary(
    store: Any,
    path_id: str,
    kp_id: str,
    *,
    transcript_text: str,
    language: str = "zh",
    job_id: str | None = None,
) -> dict[str, Any] | None:
    """Summarize a passed node and persist it on ``TutorNodeState.summary``."""
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        return None
    kp, _, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        return None
    llm_cfg, _ = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    try:
        raw = await complete_tutor_json(
            llm_cfg,
            system=tutor_prompt("summary", language),
            user_content=f"节点：{kp.name}\n\n{transcript_text or '（暂无对话记录，按节点目标汇总）'}",
            temperature=0.3,
            max_tokens=1400,
        )
        summary = normalize_node_summary(raw)
    except Exception as exc:
        logger.warning("Node summary generation failed for %s/%s: %s", path_id, kp_id, exc)
        return None

    def _save(tx: Any) -> dict[str, Any]:
        from deeptutor.learning.models import TutorNodeState
        from deeptutor.learning.storage import JobCancelledError

        if job_id and tx.is_job_cancelled(job_id):
            raise JobCancelledError(f"Job {job_id} was cancelled before saving node summary")
        node_state = tx.progress.tutor_nodes.setdefault(kp_id, TutorNodeState())
        node_state.summary = summary
        tx.touch()
        return summary

    await asyncio.to_thread(store.mutate, path_id, _save)
    return summary


async def generate_node_note(
    store: Any,
    path_id: str,
    kp_id: str,
    *,
    transcript_text: str = "",
    force: bool = False,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Generate or return cached personalized note for a mastered node."""
    if not force:
        cached = await asyncio.to_thread(store.get_tutor_note, path_id, kp_id)
        if cached is not None:
            return cached

    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    kp, _, _ = find_knowledge_point(progress, kp_id)
    if kp is None:
        raise KeyError(f"Knowledge point {kp_id!r} not found")
    if not is_mastered(progress, kp):
        raise ValueError("该节点尚未通过闸门掌握，只为已掌握节点生成学习笔记。")

    node_state = progress.tutor_nodes.get(kp_id)
    summary_text = format_summary_text(node_state.summary if node_state else None)
    recorded_mistakes: list[str] = []
    if node_state:
        for item in (node_state.summary or {}).get("mistakes") or []:
            if isinstance(item, dict) and str(item.get("point") or "").strip():
                recorded_mistakes.append(str(item["point"]).strip())
        for gap in node_state.active_gaps or []:
            if str(gap).strip():
                recorded_mistakes.append(str(gap).strip())
    exams = await asyncio.to_thread(store.list_tutor_exams, path_id, kp_id=kp_id)
    for ex in exams:
        if ex.get("status") == "graded" and (not ex.get("passed") or ex.get("gaps")):
            for gap in ex.get("gaps") or []:
                if str(gap).strip():
                    recorded_mistakes.append(str(gap).strip())
            if not ex.get("gaps") and str(ex.get("reason") or "").strip():
                recorded_mistakes.append(str(ex["reason"]).strip())
    archive_rows = await asyncio.to_thread(
        store.list_archive_entries, include_resolved=True, include_disabled=True
    )
    for row in archive_rows:
        if (
            row.get("path_id") == path_id
            and row.get("kp_id") == kp_id
            and row.get("type") == "mistake"
            and str(row.get("note") or "").strip()
        ):
            recorded_mistakes.append(str(row["note"]).strip())
    deduped_mistakes = list(dict.fromkeys(recorded_mistakes))[:8]
    has_recorded_mistake = bool(deduped_mistakes)

    if not transcript_text:
        from deeptutor.learning.tutor_exam import extract_path_transcript

        transcript_text = await extract_path_transcript(store, path_id)

    llm_cfg, _ = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    mistake_block = (
        "\n=== 真实记录的卡点/历史失分点 ===\n" + "；".join(deduped_mistakes) + "\n"
        if deduped_mistakes
        else "\n=== 卡点记录 ===\n无历史卡点或失分记录；因此 misconception 必须输出 null（禁止编造通用误区）。\n"
    )
    user_payload = (
        f"节点：{kp.name}\n"
        + (f"目标：{kp.brief}\n" if kp.brief else "")
        + (f"\n=== 节点摘要 ===\n{summary_text}\n" if summary_text else "")
        + mistake_block
        + f"\n=== 完整教学对话 transcript ===\n{transcript_text or '（暂无详细对话）'}"
    )
    if on_stage is not None:
        maybe = on_stage("llm_note")
        if asyncio.iscoroutine(maybe):
            await maybe
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("note", language),
        user_content=user_payload,
        temperature=0.3,
        max_tokens=2200,
    )
    note = normalize_tutor_note(
        raw,
        fallback_title=kp.name,
        allow_misconception=has_recorded_mistake,
    )
    return await asyncio.to_thread(store.save_tutor_note, path_id, kp_id, note, job_id=job_id)


def export_notes_markdown(topic_name: str, entries: list[dict[str, Any]]) -> str:
    """Render all cached notes of a path into clean printable Markdown."""
    lines: list[str] = [f"# {topic_name} — 私教学习笔记", ""]
    for idx, entry in enumerate(entries, start=1):
        note = entry.get("note") or {}
        if not note:
            continue
        lines.append(f"## {idx}. {entry.get('kp_name', '')}")
        if note.get("headline"):
            lines.append(f"> {note['headline']}")
            lines.append("")
        if note.get("diagram"):
            diag = str(note["diagram"]).strip()
            lang = "svg" if diag.lstrip().startswith("<svg") else "mermaid"
            lines.append(f"```{lang}")
            lines.append(diag)
            lines.append("```")
            lines.append("")
        if note.get("points"):
            lines.append("### 核心机制")
            for pt in note["points"]:
                lines.append(f"- **{pt.get('t', '')}**：{pt.get('d', '')}")
            lines.append("")
        if isinstance(note.get("misconception"), dict):
            mc = note["misconception"]
            lines.append("### 你当时卡在哪")
            lines.append(f"- **当时误解**：{mc.get('had', '')}")
            if mc.get("why"):
                lines.append(f"- **为什么会出事**：{mc['why']}")
            if mc.get("fix"):
                lines.append(f"- **怎么扭过来的**：{mc['fix']}")
            lines.append("")
        if note.get("boundary"):
            lines.append("### 适用边界")
            for b in note["boundary"]:
                lines.append(f"- {b}")
            lines.append("")
        if note.get("recall"):
            lines.append(f"### 三个月后自测题\n{note['recall']}\n")
    return "\n".join(lines).strip() + "\n"


__all__ = [
    "empty_node_summary",
    "export_notes_markdown",
    "format_summary_text",
    "generate_node_note",
    "generate_node_summary",
    "normalize_node_summary",
    "normalize_tutor_note",
]
