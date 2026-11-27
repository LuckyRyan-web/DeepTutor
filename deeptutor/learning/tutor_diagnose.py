"""Adaptive diagnostic intake and DAG roadmap builder for Private Tutor mode."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
import uuid

from deeptutor.learning.models import (
    KnowledgePoint,
    KnowledgeType,
    LearnerProfile,
    LearningModule,
    TutorNodeState,
)
from deeptutor.learning.objective_relations import validate_objective_relations
from deeptutor.learning.tutor_llm import complete_tutor_json, resolve_tutor_llm
from deeptutor.learning.tutor_profile import format_archive_lines
from deeptutor.learning.tutor_prompts import tutor_prompt
from deeptutor.learning.storage import JobCancelledError
from deeptutor.learning.tutor_scaffold import classify_node_area

logger = logging.getLogger(__name__)

MAX_DIAG_ROUNDS = 2

_UNSURE_MARKERS = (
    "不太清楚",
    "不清楚",
    "不知道",
    "不了解",
    "不太懂",
    "不太了解",
    "不确定",
    "不是很清楚",
    "没了解",
    "没听过",
    "没接触过",
    "unsure",
    "not sure",
    "don't know",
    "do not know",
    "no idea",
)


def _is_unsure_option(text: str) -> bool:
    lowered = text.strip().lower()
    return any(marker in lowered for marker in _UNSURE_MARKERS)


def normalize_diag_ask(raw_ask: Any, *, language: str = "zh") -> list[dict[str, Any]]:
    """Normalize a batch of diagnostic questions (2-5 options each, up to 4 items)."""
    if not isinstance(raw_ask, list):
        return []
    is_en = str(language or "").strip().lower().startswith("en")
    unsure_label = "Unsure" if is_en else "不太清楚"
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_ask):
        if not isinstance(item, dict):
            continue
        q = str(item.get("q") or item.get("question") or "").strip()
        if not q:
            continue
        dim = str(item.get("dim") or f"维度{idx + 1}").strip()[:12]
        opts_raw = item.get("options")
        opts: list[str] = []
        seen_keys: set[str] = set()
        if isinstance(opts_raw, list):
            for opt in opts_raw:
                text = str(opt or "").strip()
                if not text:
                    continue
                dedupe_key = text.rstrip("。！？.!?").strip().lower()
                if dedupe_key in seen_keys:
                    continue
                seen_keys.add(dedupe_key)
                opts.append(text)
        if len(opts) < 2:
            opts = (
                [
                    "I roughly understand but am unsure of details",
                    "Heard of the concept but never used it",
                    unsure_label,
                ]
                if is_en
                else ["我大致理解但不确定细节", "听说过概念但没用过", unsure_label]
            )
        elif not any(_is_unsure_option(o) for o in opts):
            opts = [*opts[:4], unsure_label]
        out.append({"dim": dim, "q": q, "options": opts[:5]})
        if len(out) >= 4:
            break
    return out


def normalize_diag_profile(raw: Any, *, fallback_goal: str = "") -> dict[str, Any]:
    """Normalize a completed diagnostic profile."""
    data = raw if isinstance(raw, dict) else {}
    try:
        suggest_nodes = int(round(float(data.get("suggestNodes") or data.get("suggest_nodes") or 8)))
    except (TypeError, ValueError):
        suggest_nodes = 8
    suggest_nodes = max(3, min(16, suggest_nodes))
    return {
        "level": str(data.get("level") or "").strip() or "基础尚待确认",
        "evidence": [str(x).strip() for x in (data.get("evidence") or []) if str(x).strip()][:8],
        "known": [str(x).strip() for x in (data.get("known") or []) if str(x).strip()][:10],
        "gaps": [str(x).strip() for x in (data.get("gaps") or []) if str(x).strip()][:10],
        "goal": str(data.get("goal") or fallback_goal or "未说明").strip(),
        "suggestNodes": suggest_nodes,
    }


async def diagnose_step(
    store: Any,
    path_id: str,
    *,
    answers: list[str] | None = None,
    finish: bool = False,
    restart: bool = False,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Advance one round of adaptive diagnostic questioning or finalize profile."""
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
    goal_text = (topic.metadata.goal if topic else "") or progress.name or "学习主题"

    existing = None if restart else await asyncio.to_thread(store.get_latest_tutor_diagnosis, path_id)
    diag_id = existing["diag_id"] if existing else f"diag_{uuid.uuid4().hex}"
    rounds: list[dict[str, Any]] = list(existing["rounds"]) if existing else []
    pending_ask: list[dict[str, Any]] = list(existing["pending_ask"]) if existing else []

    if existing and existing["status"] == "ready" and not answers and not restart:
        return existing

    if answers is not None:
        if not pending_ask:
            raise ValueError("当前没有待回答的摸底题。")
        items = [
            {
                "dim": q.get("dim", ""),
                "q": q.get("q", ""),
                "options": q.get("options", []),
                "a": str(answers[i] if i < len(answers) else "").strip(),
            }
            for i, q in enumerate(pending_ask)
        ]
        rounds.append({"items": items})
        pending_ask = []

    # If round 1 already exists with pending questions and caller didn't supply answers, resume UI.
    if pending_ask and answers is None and not finish:
        return {
            **existing,  # type: ignore[dict-item]
            "pending_ask": normalize_diag_ask(pending_ask, language=language),
        }

    done_rounds = len(rounds)
    must_finish = bool((finish and done_rounds > 0) or done_rounds >= MAX_DIAG_ROUNDS)

    archive_rows = await asyncio.to_thread(
        store.list_archive_entries, include_resolved=False, include_disabled=False
    )
    archive_lines = format_archive_lines(archive_rows, path_id=None)

    materials = [
        src.label
        for src in (topic.sources if topic else [])
        if src.kind.value != "goal" and src.label.strip()
    ]
    lines: list[str] = [f"学习主题：{goal_text}"]
    if materials:
        lines.append(f"随附学习材料：{'、'.join(materials)}")
    if archive_lines:
        lines.append("\n以前别的课记下来的学习档案（可用来少问废题，但别全信）：\n" + "\n".join(archive_lines))
    for r_idx, r in enumerate(rounds, start=1):
        lines.append(f"\n=== 第 {r_idx} 轮摸底问答 ===")
        for item in r.get("items") or []:
            lines.append(f"[{item.get('dim', '')}] {item.get('q', '')}\n答：{item.get('a') or '（跳过没答）'}")

    lines.append(f"\n已问 {done_rounds} 轮（上限 {MAX_DIAG_ROUNDS} 轮）。")
    if must_finish:
        lines.append("**这是最后一步，必须收口**：直接输出 done:true 和 profile，不许再出题。")
    elif done_rounds == 0:
        lines.append("出第一轮：2-3 题，分别切开主题不同侧面，每道必须带 options（含「不太清楚」）。")
    else:
        lines.append("盯着上一轮的答案决定：往深探还是往浅退，或者已经够了直接收口。")

    llm_cfg, _ = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    if on_stage is not None:
        maybe = on_stage("llm_diagnose")
        if asyncio.iscoroutine(maybe):
            await maybe
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("diagnose", language),
        user_content="\n".join(lines),
        temperature=0.6,
        max_tokens=1800,
    )

    if (raw.get("done") or must_finish) and isinstance(raw.get("profile"), dict):
        profile = normalize_diag_profile(raw.get("profile"), fallback_goal=goal_text)
        return await asyncio.to_thread(
            store.save_tutor_diagnosis,
            path_id,
            diag_id=diag_id,
            status="ready",
            rounds=rounds,
            pending_ask=[],
            profile=profile,
            job_id=job_id,
        )

    ask = normalize_diag_ask(raw.get("ask"), language=language)
    if not must_finish and ask:
        return await asyncio.to_thread(
            store.save_tutor_diagnosis,
            path_id,
            diag_id=diag_id,
            status="diagnosing",
            rounds=rounds,
            pending_ask=ask,
            profile={},
            job_id=job_id,
        )

    if isinstance(raw.get("profile"), dict):
        profile = normalize_diag_profile(raw.get("profile"), fallback_goal=goal_text)
    else:
        evidence = [
            f"{item.get('q', '')[:30]} -> {item.get('a', '')}"
            for r in rounds
            for item in (r.get("items") or [])
            if item.get("a")
        ]
        profile = normalize_diag_profile({"evidence": evidence}, fallback_goal=goal_text)
    return await asyncio.to_thread(
        store.save_tutor_diagnosis,
        path_id,
        diag_id=diag_id,
        status="ready",
        rounds=rounds,
        pending_ask=[],
        profile=profile,
        job_id=job_id,
    )


def strip_cycles_from_dag(modules: list[LearningModule]) -> None:
    """Break any accidental cycles in ``prerequisite_ids`` in-place while keeping DAG valid."""
    all_points = [kp for mod in modules for kp in mod.knowledge_points]
    valid_ids = {kp.id for kp in all_points}
    for kp in all_points:
        kp.prerequisite_ids = [
            pid for pid in dict.fromkeys(kp.prerequisite_ids) if pid in valid_ids and pid != kp.id
        ]

    visiting: set[str] = set()
    visited: set[str] = set()
    by_id = {kp.id: kp for kp in all_points}

    def dfs(kp_id: str) -> None:
        if kp_id in visited:
            return
        visiting.add(kp_id)
        kept: list[str] = []
        for prereq in by_id[kp_id].prerequisite_ids:
            if prereq in visiting:
                continue  # drop back-edge
            kept.append(prereq)
            dfs(prereq)
        by_id[kp_id].prerequisite_ids = kept
        visiting.remove(kp_id)
        visited.add(kp_id)

    for kp in all_points:
        dfs(kp.id)


async def build_roadmap_from_diagnosis(
    store: Any,
    path_id: str,
    *,
    diag_id: str | None = None,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Generate and commit a DAG roadmap tailored to the diagnostic profile."""
    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")
    topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
    diag = (
        await asyncio.to_thread(store.get_tutor_diagnosis, diag_id)
        if diag_id
        else await asyncio.to_thread(store.get_latest_tutor_diagnosis, path_id)
    )
    profile_data = (diag or {}).get("profile") or {}
    goal_text = (topic.metadata.goal if topic else "") or progress.name or "学习路线"

    archive_rows = await asyncio.to_thread(
        store.list_archive_entries, include_resolved=False, include_disabled=False
    )
    archive_lines = format_archive_lines(archive_rows, path_id=None)

    materials_text: list[str] = []
    if topic:
        for src in topic.sources:
            if src.kind.value != "goal":
                snippet = f" - {src.label}"
                if src.excerpt.strip():
                    snippet += f"\n   摘要：{src.excerpt.strip()[:1200]}"
                materials_text.append(snippet)

    prompt_parts = [f"学习主题：{goal_text}"]
    if profile_data:
        prompt_parts.append(
            "\n摸底画像（问答实测出来，比自评可信）：\n"
            f"- 当前水平：{profile_data.get('level', '')}\n"
            f"- 目的：{profile_data.get('goal', '')}\n"
            f"- 已经稳的（压缩或跳过）：{'；'.join(profile_data.get('known') or []) or '无'}\n"
            f"- 明确不会的（拆细重点覆盖）：{'；'.join(profile_data.get('gaps') or []) or '无'}\n"
            f"- 依据原话：{'；'.join(profile_data.get('evidence') or []) or '无'}\n"
            f"- 建议总节点数：{profile_data.get('suggestNodes', 8)}"
        )
    if archive_lines:
        prompt_parts.append("\n跨路径学习档案：\n" + "\n".join(archive_lines))
    if materials_text:
        prompt_parts.append("\n随附材料（节点拆解贴着材料实际内容走）：\n" + "\n".join(materials_text))

    if on_stage is not None:
        await on_stage("llm_roadmap")
    llm_cfg, _ = resolve_tutor_llm(progress.tutor_config.grader_llm, prefer_task=True)
    raw = await complete_tutor_json(
        llm_cfg,
        system=tutor_prompt("roadmap", language),
        user_content="\n".join(prompt_parts),
        temperature=0.4,
        max_tokens=3200,
    )

    raw_modules = raw.get("modules")
    if not isinstance(raw_modules, list) or not raw_modules:
        # Support flat {"nodes": [...]} fallback shape too
        flat_nodes = raw.get("nodes")
        if isinstance(flat_nodes, list) and flat_nodes:
            raw_modules = [{"name": raw.get("title") or goal_text, "objective": raw.get("goal") or "", "nodes": flat_nodes}]
        else:
            raise ValueError("路线图生成失败：模型未返回有效模块列表。")

    # First pass: assign durable KP IDs and map ref/index -> kp_id for prerequisites.
    modules: list[LearningModule] = []
    ref_to_kp_id: dict[str, str] = {}
    pending_prereqs: list[tuple[KnowledgePoint, list[Any]]] = []
    flat_index = 0

    for m_idx, mod_raw in enumerate(raw_modules):
        if not isinstance(mod_raw, dict):
            continue
        mod_id = f"mod_{uuid.uuid4().hex[:10]}"
        nodes_raw = mod_raw.get("nodes") or mod_raw.get("knowledge_points") or []
        kps: list[KnowledgePoint] = []
        for n_raw in nodes_raw:
            if not isinstance(n_raw, dict):
                continue
            title = str(n_raw.get("title") or n_raw.get("name") or "").strip()
            if not title:
                continue
            kp_id = f"kp_{uuid.uuid4().hex[:10]}"
            ref = str(n_raw.get("ref") or "").strip()
            if ref:
                ref_to_kp_id[ref] = kp_id
            ref_to_kp_id[str(flat_index)] = kp_id
            flat_index += 1

            raw_kind = str(n_raw.get("kind") or n_raw.get("skill_kind") or "concept").strip().lower()
            skill_kind = "skill" if raw_kind == "skill" else "concept"
            kp_type = KnowledgeType.PROCEDURE if skill_kind == "skill" else KnowledgeType.CONCEPT
            kp = KnowledgePoint(
                id=kp_id,
                name=title[:120],
                type=kp_type,
                module_id=mod_id,
                brief=str(n_raw.get("brief") or "").strip()[:400],
                skill_kind=skill_kind,
            )
            kps.append(kp)
            pending_prereqs.append((kp, list(n_raw.get("prereq") or n_raw.get("prerequisite_ids") or [])))
        if kps:
            modules.append(
                LearningModule(
                    id=mod_id,
                    name=str(mod_raw.get("name") or f"模块 {m_idx + 1}").strip()[:120],
                    order=m_idx,
                    objective=str(mod_raw.get("objective") or "").strip()[:300],
                    knowledge_points=kps,
                )
            )

    if not modules:
        raise ValueError("路线图没有包含任何有效知识节点。")

    for kp, raw_refs in pending_prereqs:
        resolved: list[str] = []
        for ref in raw_refs:
            target = ref_to_kp_id.get(str(ref).strip())
            if target and target != kp.id and target not in resolved:
                resolved.append(target)
        kp.prerequisite_ids = resolved

    strip_cycles_from_dag(modules)
    validate_objective_relations(modules, topic.sources if topic else [])

    known_list = [str(x) for x in (profile_data.get("known") or [])]
    gaps_list = [str(x) for x in (profile_data.get("gaps") or [])]
    suggested_title = str(raw.get("title") or "").strip()[:160]

    def _commit(tx: Any) -> None:
        from deeptutor.learning.service import LearningService

        if job_id and tx.is_job_cancelled(job_id):
            raise JobCancelledError(f"Job {job_id} was cancelled before committing roadmap")
        svc = LearningService(store)
        if suggested_title and (not tx.progress.name or tx.progress.name == goal_text[:32]):
            tx.progress.name = suggested_title
        svc.replace_modules(tx.progress, modules)
        tx.progress.current_module_id = modules[0].id
        tx.progress.current_kp_index = 0
        tx.progress.focused_kp_id = ""
        tx.progress.tutor_nodes = {
            kp.id: TutorNodeState(
                diag_area=classify_node_area(kp.name, kp.brief, known_list, gaps_list)
            )
            for mod in modules
            for kp in mod.knowledge_points
        }
        if profile_data:
            tx.progress.learner_profile = LearnerProfile(
                prior_knowledge="；".join(known_list)[:600],
                target_level=str(profile_data.get("level") or "")[:600],
                notes="缺失重点：" + ("；".join(gaps_list) if gaps_list else "无"),
            )
        tx.touch()
        tx.emit(
            "tutor.roadmap_built",
            {"module_count": len(modules), "kp_count": flat_index},
        )

    await asyncio.to_thread(store.mutate, path_id, _commit)

    if diag is not None:
        await asyncio.to_thread(
            store.save_tutor_diagnosis,
            path_id,
            diag_id=diag["diag_id"],
            status="applied",
            rounds=diag["rounds"],
            pending_ask=[],
            profile=profile_data,
        )
        ev_text = "；".join(profile_data.get("evidence") or [])
        if profile_data.get("level"):
            await asyncio.to_thread(
                store.add_archive_entry,
                entry_type="level",
                note=str(profile_data["level"]),
                evidence=ev_text,
                path_id=path_id,
            )
        for item in known_list[:5]:
            await asyncio.to_thread(
                store.add_archive_entry,
                entry_type="strength",
                note=item,
                evidence=ev_text,
                path_id=path_id,
            )
        for item in gaps_list[:5]:
            await asyncio.to_thread(
                store.add_archive_entry,
                entry_type="gap",
                note=item,
                evidence=ev_text,
                path_id=path_id,
            )

    updated = await asyncio.to_thread(store.load, path_id)
    return {
        "path_id": path_id,
        "modules": [m.model_dump(mode="json") for m in (updated.modules if updated else modules)],
        "diag_id": diag["diag_id"] if diag else "",
    }


__all__ = [
    "MAX_DIAG_ROUNDS",
    "build_roadmap_from_diagnosis",
    "diagnose_step",
    "normalize_diag_ask",
    "normalize_diag_profile",
    "strip_cycles_from_dag",
]
