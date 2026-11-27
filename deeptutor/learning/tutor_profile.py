"""Cross-path learner archive selection, annotation, and mistake resolution.

Implements the exact scope & freshness rules from ai-tutor's profile engine:
- Without ``path_id`` (diagnosis / roadmap): all active archive rows across paths
  are eligible background.
- With ``path_id`` (teaching): all own-path entries (up to ``OWN_CAP``) + other
  paths' learner-level attributes (``background``, ``level``, ``preference``) +
  up to ``CROSS_MISTAKES`` most recent cross-path mistakes (labeled with source path).
- Mistakes resolve bidirectionally at the ``(path_id, kp_id)`` boundary.
"""

from __future__ import annotations

from typing import Any

CROSS_TYPES = frozenset({"background", "level", "preference"})
CROSS_MISTAKES = 3
OWN_CAP = 20
OTHER_CAP = 8
TYPE_ORDER = ("level", "background", "preference", "strength", "gap", "mistake")


def _freshness_key(row: dict[str, Any]) -> tuple[float, int]:
    ts = row.get("checked_at")
    if ts is None:
        ts = row.get("created_at") or 0.0
    try:
        numeric = float(ts)
    except (TypeError, ValueError):
        numeric = 0.0
    return (numeric, int(row.get("id") or 0))


def archive_scope(row: dict[str, Any], path_id: str | None = None) -> str | None:
    """Classify an archive entry relative to *path_id* as 'own', 'cross', or None."""
    if not path_id:
        return "cross"
    if row.get("path_id") == path_id:
        return "own"
    entry_type = str(row.get("type") or "")
    if entry_type == "mistake" or entry_type in CROSS_TYPES:
        return "cross"
    return None


def select_archive_rows(
    rows: list[dict[str, Any]],
    *,
    path_id: str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Select active ``own`` and ``others`` archive rows for prompt injection."""
    active = [r for r in rows if not r.get("disabled") and not r.get("resolved")]
    own = [r for r in active if archive_scope(r, path_id) == "own"]
    rest = [r for r in active if archive_scope(r, path_id) == "cross"]

    if path_id:
        non_mistakes = [r for r in rest if r.get("type") != "mistake"]
        mistakes = sorted(
            (r for r in rest if r.get("type") == "mistake"),
            key=_freshness_key,
            reverse=True,
        )[:CROSS_MISTAKES]
        carried = non_mistakes + mistakes
    else:
        carried = rest

    own_sorted = sorted(own, key=_freshness_key, reverse=True)[:OWN_CAP]
    others_sorted = sorted(carried, key=_freshness_key, reverse=True)[:OTHER_CAP]
    return {"own": own_sorted, "others": others_sorted}


def annotate_archive_rows(
    rows: list[dict[str, Any]],
    *,
    path_id: str | None = None,
) -> list[dict[str, Any]]:
    """Annotate every archive row with ``used`` and ``reason`` for the UI."""
    selected = select_archive_rows(rows, path_id=path_id)
    own_ids = {int(r["id"]) for r in selected["own"] if r.get("id") is not None}
    cross_ids = {int(r["id"]) for r in selected["others"] if r.get("id") is not None}

    annotated: list[dict[str, Any]] = []
    for row in sorted(rows, key=_freshness_key, reverse=True):
        row_id = row.get("id")
        eligible = archive_scope(row, path_id) is not None
        if row.get("disabled"):
            reason = "disabled"
        elif row.get("resolved"):
            reason = "resolved"
        elif row_id in own_ids:
            reason = "own"
        elif row_id in cross_ids:
            reason = "cross"
        elif eligible:
            reason = "capped"
        else:
            reason = "scoped-out"
        annotated.append(
            {
                **row,
                "used": reason in {"own", "cross"},
                "reason": reason,
            }
        )
    return annotated


def format_archive_lines(
    rows: list[dict[str, Any]],
    *,
    path_id: str | None = None,
) -> list[str]:
    """Render selected archive entries into model-ready lines."""
    selected = select_archive_rows(rows, path_id=path_id)
    lines: list[str] = []
    for row in selected["own"]:
        lines.append(f"[{row['type']}] {row['note']}")
    for row in selected["others"]:
        source_name = str(row.get("path_name") or "").strip()
        suffix = f"（来自「{source_name}」）" if source_name else ""
        lines.append(f"[{row['type']}] {row['note']}{suffix}")
    return lines


def recheck_kp_mistakes(store: Any, path_id: str, kp_id: str, *, passed: bool) -> int:
    """Resolve or reopen archive mistakes specifically for ``(path_id, kp_id)``."""
    return store.recheck_archive_mistakes(path_id, kp_id, passed=passed)


__all__ = [
    "CROSS_MISTAKES",
    "CROSS_TYPES",
    "OTHER_CAP",
    "OWN_CAP",
    "TYPE_ORDER",
    "annotate_archive_rows",
    "archive_scope",
    "format_archive_lines",
    "recheck_kp_mistakes",
    "select_archive_rows",
]
