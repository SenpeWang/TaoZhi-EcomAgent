"""从运行配置构建 Provider 目录与故障转移链。"""

from __future__ import annotations

from typing import Any

from taozhi.domain.ai.types import Model
from taozhi.infrastructure.ai.fallback import FallbackProvider
from taozhi.infrastructure.ai.models import Models
from taozhi.infrastructure.ai.openai_compatible import OpenAICompatibleProvider, ProviderConfig


def _add(
    entries: list[tuple[object, Model]],
    *,
    endpoint_id: str,
    label: str,
    base_url: str,
    api_key: str,
    model_id: str,
    max_tokens: int,
    timeout: float,
    budget_seconds: float,
) -> None:
    """把有密钥的通道加入回退链。"""
    if not base_url or not api_key:
        return
    model = Model(
        id=model_id,
        name=model_id,
        provider=endpoint_id,
        api="openai-completions",
        base_url=base_url,
        context_window=131072,
        max_tokens=max_tokens,
    )
    config = ProviderConfig(
        id=endpoint_id,
        name=label,
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        models=(model,),
        timeout=timeout,
        budget_seconds=budget_seconds,
    )
    entries.append((OpenAICompatibleProvider(config), model))


def build_default_fallback(
    settings: Any,
    *,
    allow_overseas: bool = True,
    tier: str = "fast",
) -> FallbackProvider:
    """按路由优先级与模型档位构建 Provider 回退链。"""
    max_tokens = int(getattr(settings, "llm_max_tokens", 8192) or 8192)
    timeout = float(getattr(settings, "llm_timeout", 120.0) or 120.0)
    budget_seconds = float(getattr(settings, "llm_call_budget_seconds", 180.0) or 180.0)
    base_target = str(getattr(settings, "model", "") or "sensenova-6.8-flash")
    strong_override = str(getattr(settings, "strong_model", "") or "").strip()
    target = strong_override if (str(tier).lower() == "strong" and strong_override) else base_target
    bailian_target = (
        strong_override
        if (str(tier).lower() == "strong" and strong_override)
        else str(getattr(settings, "bailian_model", "") or "deepseek-v4.1-flash")
    )
    entries: list[tuple[object, Model]] = []
    _add(
        entries,
        endpoint_id="bailian",
        label="阿里云百炼",
        base_url=str(getattr(settings, "bailian_base_url", "")),
        api_key=str(getattr(settings, "bailian_api_key", "")),
        model_id=bailian_target,
        max_tokens=max_tokens,
        timeout=timeout,
        budget_seconds=budget_seconds,
    )
    if allow_overseas:
        _add(
            entries,
            endpoint_id="sensenova_overseas",
            label="商汤海外版",
            base_url=str(getattr(settings, "sensenova_overseas_base_url", "")),
            api_key=str(getattr(settings, "sensenova_overseas_api_key", "")),
            model_id=str(getattr(settings, "sensenova_overseas_model", "") or target),
            max_tokens=max_tokens,
            timeout=timeout,
            budget_seconds=budget_seconds,
        )
    _add(
        entries,
        endpoint_id="dots",
        label="Dots",
        base_url=str(getattr(settings, "dots_base_url", "")),
        api_key=str(getattr(settings, "dots_api_key", "")),
        model_id=str(getattr(settings, "dots_model", "") or "dots3-note-prev"),
        max_tokens=max_tokens,
        timeout=timeout,
        budget_seconds=budget_seconds,
    )
    _add(
        entries,
        endpoint_id="sensenova_cn_primary",
        label="商汤国内版",
        base_url=str(getattr(settings, "base_url", "")),
        api_key=str(getattr(settings, "api_key", "")),
        model_id=target,
        max_tokens=max_tokens,
        timeout=timeout,
        budget_seconds=budget_seconds,
    )
    _add(
        entries,
        endpoint_id="sensenova_cn_secondary",
        label="商汤国内备选",
        base_url=str(getattr(settings, "base_url", "")),
        api_key=str(getattr(settings, "sensenova_cn_secondary_api_key", "")),
        model_id=target,
        max_tokens=max_tokens,
        timeout=timeout,
        budget_seconds=budget_seconds,
    )
    default = Model(
        id=target,
        name=target,
        provider="taozhi",
        api="openai-completions",
        base_url="",
        context_window=131072,
        max_tokens=max_tokens,
    )
    return FallbackProvider(
        id="taozhi", model=default, entries=tuple(entries), budget_seconds=budget_seconds
    )


def build_default_models(
    settings: Any, *, allow_overseas: bool = True, tier: str = "fast"
) -> Models:
    """构造注册了默认回退链的 Models。"""
    models = Models()
    models.register(build_default_fallback(settings, allow_overseas=allow_overseas, tier=tier))
    return models


__all__ = ["build_default_fallback", "build_default_models"]
