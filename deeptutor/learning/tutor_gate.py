"""Deterministic four-dimensional mastery gate for Private Tutor mode.

Never delegates pass/fail decisions to an LLM: the independent examiner model
provides only the four dimension scores, while pure arithmetic here decides
whether the learner unlocks the next knowledge point.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

TUTOR_DIMS: tuple[tuple[str, str], ...] = (
    ("accuracy", "准确性"),
    ("depth", "理解深度"),
    ("transfer", "举一反三"),
    ("discrimination", "辨别能力"),
)

DEFAULT_THRESHOLD = 80
DEFAULT_FLOOR = 60
ESCALATE_ATTEMPTS = 3


def clamp_score(value: Any) -> int:
    """Round and clamp an arbitrary score value to [0, 100]."""
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(numeric):
        return 0
    rounded = int(math.floor(numeric + 0.5)) if numeric >= 0 else int(math.ceil(numeric - 0.5))
    return max(0, min(100, rounded))


def evaluate_four_dim_gate(
    dims: Mapping[str, Any],
    *,
    threshold: int = DEFAULT_THRESHOLD,
    floor: int = DEFAULT_FLOOR,
    attempts: int = 1,
) -> dict[str, Any]:
    """Evaluate the deterministic four-dimensional gate.

    Args:
        dims: Mapping containing ``accuracy``, ``depth``, ``transfer``, ``discrimination``.
        threshold: Minimum average score required to unlock (default 80).
        floor: Minimum score required on every individual dimension (default 60).
        attempts: Current cumulative attempt count (used to flag 3-attempt escalation).
    """
    normalized_dims: dict[str, int] = {}
    entries: list[dict[str, Any]] = []
    for key, label in TUTOR_DIMS:
        value = clamp_score(dims.get(key))
        normalized_dims[key] = value
        entries.append({"key": key, "label": label, "value": value})

    avg_score = int(math.floor((sum(e["value"] for e in entries) / len(entries)) + 0.5))
    weakest = min(entries, key=lambda item: item["value"])
    threshold = max(0, min(100, int(threshold)))
    floor = max(0, min(100, int(floor)))

    if weakest["value"] < floor:
        return {
            "passed": False,
            "score": avg_score,
            "threshold": threshold,
            "floor": floor,
            "dims": normalized_dims,
            "weakest": dict(weakest),
            "reason": (
                f"「{weakest['label']}」只有 {weakest['value']} 分，低于 {floor} 分底线。"
                f"均分 {avg_score} 也不放行——这一维塌了说明这个概念还没立起来。"
            ),
            "escalate": attempts >= ESCALATE_ATTEMPTS,
        }

    if avg_score < threshold:
        return {
            "passed": False,
            "score": avg_score,
            "threshold": threshold,
            "floor": floor,
            "dims": normalized_dims,
            "weakest": dict(weakest),
            "reason": (
                f"均分 {avg_score}，距离及格线 {threshold} 分还差 {threshold - avg_score} 分。"
                f"最弱的是「{weakest['label']}」{weakest['value']} 分。"
            ),
            "escalate": attempts >= ESCALATE_ATTEMPTS,
        }

    return {
        "passed": True,
        "score": avg_score,
        "threshold": threshold,
        "floor": floor,
        "dims": normalized_dims,
        "weakest": dict(weakest),
        "reason": f"均分 {avg_score}（≥ {threshold}），四维都在 {floor} 分以上。解锁下一步。",
        "escalate": False,
    }


__all__ = [
    "DEFAULT_FLOOR",
    "DEFAULT_THRESHOLD",
    "ESCALATE_ATTEMPTS",
    "TUTOR_DIMS",
    "clamp_score",
    "evaluate_four_dim_gate",
]
