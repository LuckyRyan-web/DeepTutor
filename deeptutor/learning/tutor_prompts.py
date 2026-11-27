"""Prompt loader and turn-context builder for Socratic Private Tutor mode."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from deeptutor.learning.tutor_commands import command_directive
from deeptutor.learning.tutor_personas import format_learner_prefs_block, get_persona
from deeptutor.learning.tutor_scaffold import SCAFFOLD_INSTRUCTIONS, build_nudges, compute_scaffold_stage

_PROMPTS_ROOT = Path(__file__).resolve().parents[1] / "capabilities" / "mastery" / "prompts"
_CACHE: dict[str, dict[str, Any]] = {}


def load_socratic_prompts(language: str = "zh") -> dict[str, Any]:
    """Load the socratic_tutor YAML pack for *language* (fallback: zh)."""
    lang = "en" if str(language or "").lower().startswith("en") else "zh"
    if lang in _CACHE:
        return _CACHE[lang]
    path = _PROMPTS_ROOT / lang / "socratic_tutor.yaml"
    if not path.exists():
        path = _PROMPTS_ROOT / "zh" / "socratic_tutor.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    _CACHE[lang] = data
    return data


def tutor_prompt(key: str, language: str = "zh") -> str:
    """Fetch a prompt string from ``socratic_tutor.yaml`` by dotted key."""
    data: Any = load_socratic_prompts(language)
    for part in key.split("."):
        if isinstance(data, dict):
            data = data.get(part)
        else:
            data = None
            break
    if data is None and str(language or "").lower().startswith("en"):
        return tutor_prompt(key, "zh")
    return str(data or "").strip()


def compose_teach_system_blocks(
    *,
    persona: str = "warm",
    learner_prefs: str = "",
    language: str = "zh",
) -> tuple[str, str, str]:
    """Return ``(general_rules, persona_and_prefs, runtime_policy)`` for teaching."""
    general = tutor_prompt("general", language)
    p = get_persona(persona)
    prefs_block = format_learner_prefs_block(learner_prefs)
    persona_block = "\n\n".join(part for part in (p.system, prefs_block) if part)
    runtime_policy = tutor_prompt("runtime_policy", language)
    return general, persona_block, runtime_policy


def build_tutor_turn_context(
    *,
    topic_name: str,
    goal: str,
    kp_idx: int,
    kp_total: int,
    kp_id: str,
    kp_name: str,
    kp_brief: str,
    skill_kind: str,
    turns: int,
    attempts: int,
    latest_score: int | None,
    threshold: int,
    active_gaps: list[str],
    diag_area: str,
    persona: str,
    prev_summary_text: str = "",
    archive_lines: list[str] | None = None,
    material_names: list[str] | None = None,
    exam_record_text: str = "",
    command_id: str = "",
    command_args: str = "",
    opening: bool = False,
) -> str:
    """Build the dynamic per-turn context injected at the end of the prompt."""
    lines: list[str] = ["[Private Tutor Turn Context]"]
    lines.append("## 当前私教状态")
    lines.append(f"主题：{topic_name}" + (f"（目标：{goal}）" if goal else ""))
    kind_label = "操作型 skill（考核需交真实产出）" if skill_kind == "skill" else "概念型 concept"
    lines.append(f"当前节点：{kp_idx}/{kp_total} · {kp_name}（ID: {kp_id} · {kind_label}）")
    if kp_brief:
        lines.append(f"本节要讲清楚的核心机制：{kp_brief}")
    score_note = f" · 上次 {latest_score} 分（过关线 {threshold} 分）" if latest_score is not None else f" · 过关线 {threshold} 分"
    lines.append(f"本节点已对话 {turns} 轮 · 已考核 {attempts} 次{score_note}")

    if active_gaps:
        lines.append("")
        lines.append("## 上次没过，差在这几处 —— 本轮只针对它们换角度重教")
        for gap in active_gaps:
            lines.append(f"- {gap}")

    if prev_summary_text:
        lines.append("")
        lines.append("## 上一个节点教过什么（用一句话把它自然接到本节）")
        lines.append(prev_summary_text)

    if archive_lines:
        lines.append("")
        lines.append("## 跨路径学习档案（从这儿接他，不要直接背给他听）")
        for item in archive_lines:
            lines.append(f"- {item}")

    if material_names:
        lines.append("")
        lines.append("## 本课材料（事实来源，冲突时以它为准）")
        for name in material_names:
            lines.append(f"- {name}")

    has_command = bool(command_id)
    if not has_command:
        stage = compute_scaffold_stage(turns=turns, attempts=attempts, diag_area=diag_area)
        scaffold_text = SCAFFOLD_INSTRUCTIONS.get(stage, "")
        if scaffold_text:
            lines.append("")
            lines.append("## 这一轮的起步方式")
            lines.append(scaffold_text)
        nudges = build_nudges(
            turns=turns,
            attempts=attempts,
            has_gaps=bool(active_gaps),
            persona=persona,
        )
        if nudges:
            lines.append("")
            lines.append("## 教学节奏提示")
            for nudge in nudges:
                lines.append(f"- {nudge}")

    if opening:
        lines.append("")
        lines.append(
            "## 这是这一节的开场\n"
            "学习者还没说话 —— 是你先开口。不要说「准备好了吗」「我们开始吧」这种空转话，\n"
            "直接切入这一节要讲清楚的点：一句话说明白这节要解决什么，讲一个最小单元，然后抛第一个问题。"
        )

    if exam_record_text:
        lines.append("")
        lines.append(exam_record_text)

    if has_command:
        directive = command_directive(command_id, command_args)
        if directive:
            lines.append("")
            lines.append(directive)

    lines.append("")
    lines.append(
        f"状态行严格写成：`[节点 {kp_idx}/{kp_total} · {kp_name} · {latest_score or 0} 分 · 第 {attempts} 考 · 动作]`，"
        "把末尾「动作」替换为九选一白名单中的实际教学动作（示范/补步/提问/反例/反问/复述/类比/拆小/画图）。"
    )
    return "\n".join(lines)


__all__ = [
    "build_tutor_turn_context",
    "compose_teach_system_blocks",
    "load_socratic_prompts",
    "tutor_prompt",
]
