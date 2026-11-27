"""Fading scaffold stages, teaching move tracking, and nudges for Private Tutor."""

from __future__ import annotations

import re
from typing import Literal

from deeptutor.learning.tutor_personas import get_persona

Stage = Literal["worked", "faded", "independent"]
Area = Literal["gap", "known", "unknown"]

SCAFFOLD_INSTRUCTIONS: dict[Stage, str] = {
    "worked": (
        "这一节摸底时他明确说不会，而且才刚开始 —— **先完整做一遍给他看**："
        "一个具体的小例子，每一步都写出来，包括你为什么这么走。做完不要问「懂了吗」，"
        "而是指着其中一步问他「这一步为什么必须是这样」。"
    ),
    "faded": (
        "他已经看过一遍完整的了 —— 这次给一个同类的小例子，**做到最后一步停住**，"
        "把那一步留给他补。别重讲机制，只在他补错时指出矛盾。"
    ),
    "independent": "撤掉支架：直接给场景、抛问题，不要先做示范。",
}

TEACHING_MOVES: tuple[str, ...] = (
    "示范",
    "补步",
    "提问",
    "反例",
    "反问",
    "复述",
    "类比",
    "拆小",
    "画图",
)

MATCH_THRESHOLD = 0.34
_PUNCT_RE = re.compile(r"[\s，。、,.:：;；!！?？()（）【】\[\]「」/·\-]+")
_STATUS_HEADER_RE = re.compile(
    r"^[ \t]*(?:`|\*\*)?\s*\[(?:节点|Node)[^\]\n]{2,120}\]\s*(?:`|\*\*)?[ \t]*\n?",
    re.MULTILINE,
)
_STATUS_LINE_EXTRACT_RE = re.compile(r"\[(?:节点|Node)[^\]\n]{2,120}\]")


def compute_scaffold_stage(*, turns: int, attempts: int, diag_area: str) -> Stage:
    """Return the fading scaffold stage for the current turn.

    Scaffolding is intentionally conservative: applied only when diagnosis flagged
    this node as a gap and before the learner has attempted an exam.
    """
    if attempts > 0 or diag_area != "gap":
        return "independent"
    if turns <= 1:
        return "worked"
    if turns <= 3:
        return "faded"
    return "independent"


def _bigrams(text: str) -> set[str]:
    cleaned = _PUNCT_RE.sub("", str(text or "")).lower()
    if len(cleaned) < 2:
        return set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def bigram_overlap(left: str, right: str) -> float:
    """Character-bigram overlap normalized by the shorter string's bigram count."""
    a = _bigrams(left)
    b = _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def classify_node_area(
    title: str,
    brief: str,
    known: list[str] | None,
    gaps: list[str] | None,
) -> Area:
    """Match a node against diagnostic known/gap claims (gap wins on tie)."""

    def _hits(claims: list[str] | None) -> bool:
        for claim in claims or ():
            score = max(bigram_overlap(claim, title), bigram_overlap(claim, brief))
            if score >= MATCH_THRESHOLD:
                return True
        return False

    if _hits(gaps):
        return "gap"
    if _hits(known):
        return "known"
    return "unknown"


def parse_teaching_move(text: str) -> str | None:
    """Extract the whitelisted teaching move from the assistant's status header line."""
    first_line = str(text or "").split("\n", 1)[0]
    match = _STATUS_LINE_EXTRACT_RE.search(first_line)
    if not match:
        return None
    inner = match.group(0).strip("[]")
    last = inner.split("·")[-1].strip()
    return last if last in TEACHING_MOVES else None


def strip_status_line(text: str) -> str:
    """Strip the leading status line so verification/display only see prose."""
    stripped = _STATUS_HEADER_RE.sub("", str(text or ""), count=1)
    return stripped.lstrip()


def build_nudges(
    *,
    turns: int,
    attempts: int,
    has_gaps: bool,
    persona: str | None = None,
) -> list[str]:
    """Generate pacing and remediation nudges for the private tutor turn context."""
    items: list[str] = []
    push_at = get_persona(persona).push_at
    if turns >= push_at and attempts == 0:
        items.append(
            f"已经聊了 {turns} 轮还没考过。如果核心机制已过一遍，建议提示学习者点击「考我」检验——考不过也是有效诊断信息。"
        )
    if turns >= 12:
        items.append(f"已经在本节点聊了 {turns} 轮。思考是否应该帮学习者把当前点拆得更小，或建议用大纲拆分节点。")
    if attempts >= 3:
        items.append(
            f"已经第 {attempts} 次考核未通过。先停下来和学习者确认：是当前节点太大需要拆细，还是前置概念没打牢需要回看？"
        )
    if has_gaps:
        items.append("不要重复上次失败的讲法。必须换角度、换类比，紧盯着失分点重教。")
    return items


__all__ = [
    "Area",
    "MATCH_THRESHOLD",
    "SCAFFOLD_INSTRUCTIONS",
    "Stage",
    "TEACHING_MOVES",
    "bigram_overlap",
    "build_nudges",
    "classify_node_area",
    "compute_scaffold_stage",
    "parse_teaching_move",
    "strip_status_line",
]
