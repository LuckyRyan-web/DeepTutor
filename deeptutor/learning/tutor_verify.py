"""On-demand fact verification for Private Tutor replies.

Separates teaching assertions into:
- ``supported``: backed by attached course material or primary search quote
- ``unsupported``: not mentioned in the ground truth (may still be true)
- ``disputed``: conflicting sources on the web
- ``contradicted``: conflicts with material or search evidence (surfaced first!)
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from deeptutor.learning.tutor_llm import complete_tutor_json, resolve_tutor_llm
from deeptutor.learning.tutor_prompts import tutor_prompt
from deeptutor.learning.tutor_scaffold import strip_status_line

logger = logging.getLogger(__name__)

MAX_CLAIMS = 6
MAX_SEARCHES = 3
VERDICTS = frozenset({"supported", "unsupported", "contradicted", "disputed"})
_RANK: dict[str, int] = {
    "contradicted": 0,
    "disputed": 1,
    "unsupported": 2,
    "supported": 3,
}


def _normalize_source(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        return None
    out: dict[str, str] = {
        "url": url,
        "title": str(raw.get("title") or "").strip(),
        "site": str(raw.get("site") or "").strip(),
    }
    published_at = str(raw.get("publishedAt") or raw.get("published_at") or "").strip()
    if published_at:
        out["publishedAt"] = published_at
    return out


def normalize_claims(raw: Any) -> list[dict[str, Any]]:
    """Normalize, downgrade unsubstantiated verdicts, sort conflicts first, cap to 6."""
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    claims: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)

        raw_verdict = str(entry.get("verdict") or "").strip().lower()
        verdict = raw_verdict if raw_verdict in VERDICTS else "unsupported"
        quote = str(entry.get("quote") or "").strip()
        fix = str(entry.get("fix") or "").strip()

        # Contradicted claims without any evidence/fix must not scare the learner.
        if verdict == "contradicted" and not quote and not fix:
            verdict = "unsupported"

        source = _normalize_source(entry.get("source"))
        by_raw = str(entry.get("by") or "").strip().lower()
        by = by_raw if by_raw in {"material", "search"} else None

        # Supported claims require either a source quote or a clickable URL.
        if verdict == "supported" and not quote and source is None:
            verdict = "unsupported"

        item: dict[str, Any] = {
            "text": text,
            "verdict": verdict,
            "quote": quote,
            "fix": fix,
        }
        if by:
            item["by"] = by
        if source is not None:
            item["source"] = source
        query = str(entry.get("query") or "").strip()
        if query:
            item["query"] = query
        claims.append(item)

    claims.sort(key=lambda item: _RANK.get(item["verdict"], 9))
    return claims[:MAX_CLAIMS]


def summarize_claims(claims: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute counts and overall badge level across normalized claims."""
    counts = {
        "supported": 0,
        "unsupported": 0,
        "contradicted": 0,
        "disputed": 0,
    }
    for claim in claims:
        v = str(claim.get("verdict") or "unsupported")
        if v in counts:
            counts[v] += 1
    if not claims:
        level = "none"
    elif counts["contradicted"] > 0:
        level = "bad"
    elif counts["disputed"] > 0 or counts["unsupported"] > 0:
        level = "warn"
    else:
        level = "ok"
    return {"counts": counts, "level": level}


def _collect_material_evidence(store: Any, path_id: str, progress: Any) -> list[dict[str, str]]:
    """Collect grounded text excerpts from topic sources & prepared lesson packets."""
    topic = store.get_topic(path_id, progress=progress)
    chunks: list[dict[str, str]] = []
    if topic is not None:
        for src in getattr(topic, "sources", []) or []:
            if getattr(src, "kind", None) and getattr(src.kind, "value", "") == "goal":
                continue
            excerpt = str(getattr(src, "excerpt", "") or "").strip()
            label = str(getattr(src, "label", "") or "").strip()
            if excerpt:
                chunks.append({"name": label or src.id, "text": excerpt[:6000]})
    for packet in (getattr(progress, "lesson_evidence", {}) or {}).values():
        if not isinstance(packet, dict):
            continue
        summary = str(packet.get("summary") or packet.get("content") or "").strip()
        if summary:
            chunks.append({"name": str(packet.get("title") or "lesson_evidence"), "text": summary[:4000]})
    return chunks


def _search_enabled() -> bool:
    try:
        from deeptutor.services.search import get_current_config

        cfg = get_current_config()
        return bool(cfg.get("enabled", True)) and str(cfg.get("provider") or "none") != "none"
    except Exception:
        return False


def _run_web_search(query: str) -> list[dict[str, str]]:
    from deeptutor.services.search import web_search

    raw = web_search(query, max_results=5)
    citations = raw.get("citations") or raw.get("search_results") or []
    hits: list[dict[str, str]] = []
    for entry in citations:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or entry.get("link") or "").strip()
        if not url:
            continue
        hits.append(
            {
                "url": url,
                "title": str(entry.get("title") or "").strip(),
                "site": str(entry.get("site") or entry.get("source") or "").strip(),
                "snippet": str(entry.get("snippet") or entry.get("content") or entry.get("text") or "").strip()[:900],
            }
        )
    return hits[:5]


async def verify_tutor_reply(
    store: Any,
    path_id: str,
    *,
    session_id: str,
    message_key: str,
    text: str,
    web_search: bool = False,
    language: str = "zh",
    job_id: str | None = None,
    on_stage: Any | None = None,
) -> dict[str, Any]:
    """Verify factual claims in an assistant reply on demand and cache the result."""
    cleaned_text = strip_status_line(text).strip()
    if not cleaned_text:
        raise ValueError("消息正文为空，无法核查。")

    progress = await asyncio.to_thread(store.load, path_id)
    if progress is None:
        raise KeyError(f"Mastery path {path_id!r} not found")

    materials = await asyncio.to_thread(_collect_material_evidence, store, path_id, progress)
    use_web = bool(web_search or progress.tutor_config.web_search_enabled) and _search_enabled()
    if not materials and not use_web:
        raise ValueError("本课程尚未绑定可用于核对的文字/资料摘要，且未启用联网搜索——没有事实来源时不做虚假自查。")

    tutor_sel = progress.tutor_config.verify_llm or progress.tutor_config.grader_llm
    llm_cfg, judge_name = resolve_tutor_llm(tutor_sel, prefer_task=True)
    is_self_check = False
    try:
        main_cfg, _ = resolve_tutor_llm(None, prefer_task=False)
        is_self_check = (
            getattr(llm_cfg, "model", "") == getattr(main_cfg, "model", "")
            and getattr(llm_cfg, "provider_name", "") == getattr(main_cfg, "provider_name", "")
        )
    except Exception:
        is_self_check = False
    judge_label = f"{judge_name}（与教学模型相同，仅作自查）" if is_self_check else judge_name

    claims: list[dict[str, Any]] = []
    if on_stage is not None:
        maybe = on_stage("llm_verify")
        if asyncio.iscoroutine(maybe):
            await maybe
    if materials:
        material_text = "\n\n".join(
            f"### {item['name']}\n{item['text']}" for item in materials[:6]
        )
        raw = await complete_tutor_json(
            llm_cfg,
            system=tutor_prompt("verify_material", language),
            user_content=(
                f"## 本课材料（唯一事实来源）\n{material_text}\n\n"
                f"## 私教刚讲的这段话\n{cleaned_text}"
            ),
            temperature=0.0,
            max_tokens=1800,
        )
        claims = normalize_claims(raw.get("claims"))
        for claim in claims:
            claim["by"] = "material"
    else:
        raw = await complete_tutor_json(
            llm_cfg,
            system=tutor_prompt("verify_claims_only", language),
            user_content=f"## 私教刚讲的这段话\n{cleaned_text}",
            temperature=0.0,
            max_tokens=1400,
        )
        claims = normalize_claims(raw.get("claims"))

    if use_web and claims:
        targets = [c for c in claims if c.get("verdict") == "unsupported"][:MAX_SEARCHES]
        if targets:
            if on_stage is not None:
                maybe = on_stage("web_verify")
                if asyncio.iscoroutine(maybe):
                    await maybe
            search_sys = tutor_prompt("verify_search", language)

            async def _check_one(claim: dict[str, Any]) -> dict[str, Any]:
                query = str(claim["text"])[:80]
                try:
                    hits = await asyncio.to_thread(_run_web_search, query)
                    if not hits:
                        return {**claim, "query": query}
                    evidence_lines = "\n\n".join(
                        f"[{idx}] {h['title']} ({h['site']}) - {h['url']}\n{h['snippet']}"
                        for idx, h in enumerate(hits, start=1)
                    )
                    res = await complete_tutor_json(
                        llm_cfg,
                        system=search_sys,
                        user_content=f"## 待核查断言\n{claim['text']}\n\n## 检索结果\n{evidence_lines}",
                        temperature=0.0,
                        max_tokens=1000,
                    )
                    idx = int(res.get("source_index") or 0)
                    hit = hits[idx - 1] if 1 <= idx <= len(hits) else None
                    updated = normalize_claims(
                        [
                            {
                                "text": claim["text"],
                                "verdict": res.get("verdict"),
                                "quote": res.get("quote"),
                                "fix": res.get("fix"),
                                "by": "search",
                                "query": query,
                                "source": hit,
                            }
                        ]
                    )
                    return updated[0] if updated else {**claim, "query": query}
                except Exception as exc:
                    logger.warning("Web search verification failed for claim %r: %s", query, exc)
                    return {**claim, "query": query}

            checked = await asyncio.gather(*(_check_one(t) for t in targets))
            by_text = {item["text"]: item for item in checked}
            claims = normalize_claims([by_text.get(c["text"], c) for c in claims])

    result = {
        "claims": claims,
        "summary": summarize_claims(claims),
        "judge": judge_label,
        "message_key": message_key,
    }
    if on_stage is not None:
        maybe = on_stage("save_verify")
        if asyncio.iscoroutine(maybe):
            await maybe
    await asyncio.to_thread(
        store.save_tutor_verification,
        path_id,
        session_id=session_id,
        message_key=message_key,
        result=result,
        job_id=job_id,
    )
    return result


__all__ = [
    "MAX_CLAIMS",
    "MAX_SEARCHES",
    "VERDICTS",
    "normalize_claims",
    "summarize_claims",
    "verify_tutor_reply",
]
