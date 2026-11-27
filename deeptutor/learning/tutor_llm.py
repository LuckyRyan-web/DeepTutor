"""Shared LLM resolution & JSON completion helpers for Private Tutor."""

from __future__ import annotations

import logging
from typing import Any

from deeptutor.services.config.provider_runtime import resolve_llm_runtime_config
from deeptutor.services.keypool import primary_api_key
from deeptutor.services.llm.config import LLMConfig, get_llm_config
from deeptutor.services.llm.exceptions import LLMConfigError
from deeptutor.services.llm.factory import complete_with_config
from deeptutor.services.llm.reasoning_params import RETRY_REASONING_EFFORT
from deeptutor.utils.json_parser import parse_json_response

logger = logging.getLogger(__name__)


def _llm_config_from_resolved(resolved: Any) -> LLMConfig:
    if not getattr(resolved, "model", ""):
        raise LLMConfigError("No active LLM model is configured.")
    if not getattr(resolved, "effective_url", None) and getattr(resolved, "provider_mode", "") != "oauth":
        raise LLMConfigError("No effective LLM endpoint resolved.")
    primary_key = primary_api_key(resolved.api_key)
    is_placeholder = primary_key in {None, "", "no-key", "sk-no-key-required"}
    if (
        resolved.provider_name == "openai"
        and resolved.provider_mode == "standard"
        and is_placeholder
    ):
        raise LLMConfigError("OpenAI API key is not configured.")
    return LLMConfig(
        model=resolved.model,
        api_key=resolved.api_key,
        base_url=resolved.base_url,
        effective_url=resolved.effective_url,
        binding=resolved.binding,
        provider_name=resolved.provider_name,
        provider_mode=resolved.provider_mode,
        api_version=resolved.api_version,
        extra_headers=resolved.extra_headers,
        wire_api=resolved.wire_api,
        api_format=resolved.api_format,
        reasoning_effort=resolved.reasoning_effort,
        context_window=resolved.context_window,
    )


def resolve_tutor_llm(
    selection: dict[str, Any] | None = None,
    *,
    prefer_task: bool = True,
) -> tuple[LLMConfig, str]:
    """Resolve an ``LLMConfig`` and human-readable label for independent tutor roles.

    Resolution order:
    1. Explicit ``selection`` (e.g., path-level ``grader_llm`` or ``verify_llm``)
    2. Configured ``task`` service model when ``prefer_task`` is True
    3. Default ``llm`` service config
    """
    if isinstance(selection, dict) and selection:
        try:
            resolved = resolve_llm_runtime_config(llm_selection=selection)
            cfg = _llm_config_from_resolved(resolved)
            return cfg, f"{cfg.provider_name} · {cfg.model}"
        except Exception as exc:
            logger.warning("Failed to resolve explicit tutor LLM selection, falling back: %s", exc)

    if prefer_task:
        try:
            resolved = resolve_llm_runtime_config(service_name="task")
            cfg = _llm_config_from_resolved(resolved)
            return cfg, f"{cfg.provider_name} · {cfg.model}"
        except Exception:
            pass

    cfg = get_llm_config()
    return cfg, f"{cfg.provider_name} · {cfg.model}"


async def complete_tutor_json(
    config: LLMConfig,
    *,
    system: str,
    user_content: str | list[dict[str, Any]],
    temperature: float = 0.2,
    max_tokens: int = 2400,
) -> dict[str, Any]:
    """Request a JSON object from *config*, retrying once with lower reasoning effort."""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]
    response = await complete_with_config(
        config=config,
        prompt="",
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        allow_image_fallback=False,
    )
    parsed = parse_json_response(str(response or ""), fallback=None)
    if isinstance(parsed, dict):
        return parsed

    retry_config = config.model_copy(update={"reasoning_effort": RETRY_REASONING_EFFORT})
    retry_response = await complete_with_config(
        config=retry_config,
        prompt="",
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        allow_image_fallback=False,
    )
    parsed_retry = parse_json_response(str(retry_response or ""), fallback=None)
    if isinstance(parsed_retry, dict):
        return parsed_retry
    raise ValueError(f"Tutor LLM returned non-JSON payload: {str(retry_response or response)[:240]}")


__all__ = ["complete_tutor_json", "resolve_tutor_llm"]
