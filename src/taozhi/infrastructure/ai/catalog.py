"""从运行配置构建 Provider 目录与故障转移链。"""

from __future__ import annotations

from typing import Any

from taozhi.domain.ai.types import Model
from taozhi.domain.interfaces.model_runtime import ModelEndpoint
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
    enable_thinking: bool = False,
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
    extra_body = (
        {"enable_thinking": False}
        if not enable_thinking and "dashscope" in base_url.lower()
        else None
    )
    config = ProviderConfig(
        id=endpoint_id,
        name=label,
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        models=(model,),
        timeout=timeout,
        budget_seconds=budget_seconds,
        extra_body=extra_body,
    )
    entries.append((OpenAICompatibleProvider(config), model))


def _configured_endpoints(
    settings: Any, *, allow_overseas: bool = True, tier: str = "fast"
) -> tuple[str, list[dict[str, Any]], int, float, float]:
    """按通道优先级解析所有非空凭据端点配置及预算参数。"""
    max_tokens = int(getattr(settings, "llm_max_tokens", 8192) or 8192)
    timeout = float(getattr(settings, "llm_timeout", 120.0) or 120.0)
    budget_seconds = float(getattr(settings, "llm_call_budget_seconds", 180.0) or 180.0)
    base_target = str(getattr(settings, "model", "") or "sensenova-6.9-flash")
    strong_override = str(getattr(settings, "strong_model", "") or "").strip()
    is_strong = str(tier).lower() == "strong" and bool(strong_override)
    target = strong_override if is_strong else base_target
    bailian_target = (
        strong_override
        if is_strong
        else str(getattr(settings, "bailian_model", "") or "deepseek-v4.1-flash")
    )
    candidates: list[dict[str, Any]] = [
        {
            "endpoint_id": "bailian",
            "label": "阿里云百炼",
            "base_url": str(getattr(settings, "bailian_base_url", "") or ""),
            "api_key": str(getattr(settings, "bailian_api_key", "") or ""),
            "model_id": bailian_target,
        }
    ]
    if allow_overseas:
        candidates.append(
            {
                "endpoint_id": "sensenova_overseas",
                "label": "商汤海外版",
                "base_url": str(getattr(settings, "sensenova_overseas_base_url", "") or ""),
                "api_key": str(getattr(settings, "sensenova_overseas_api_key", "") or ""),
                "model_id": str(getattr(settings, "sensenova_overseas_model", "") or target),
            }
        )
    candidates.extend(
        [
            {
                "endpoint_id": "dots",
                "label": "Dots",
                "base_url": str(getattr(settings, "dots_base_url", "") or ""),
                "api_key": str(getattr(settings, "dots_api_key", "") or ""),
                "model_id": str(getattr(settings, "dots_model", "") or "dots3-note-prev"),
            },
            {
                "endpoint_id": "sensenova_cn_primary",
                "label": "商汤国内版",
                "base_url": str(getattr(settings, "base_url", "") or ""),
                "api_key": str(getattr(settings, "api_key", "") or ""),
                "model_id": target,
            },
            {
                "endpoint_id": "sensenova_cn_secondary",
                "label": "商汤国内备选",
                "base_url": str(getattr(settings, "base_url", "") or ""),
                "api_key": str(getattr(settings, "sensenova_cn_secondary_api_key", "") or ""),
                "model_id": target,
            },
        ]
    )
    configured = [
        item
        for item in candidates
        if item["base_url"].strip() and item["api_key"].strip() and item["model_id"].strip()
    ]
    return target, configured, max_tokens, timeout, budget_seconds


def build_default_fallback(
    settings: Any,
    *,
    allow_overseas: bool = True,
    tier: str = "fast",
) -> FallbackProvider:
    """按路由优先级与模型档位构建 Provider 回退链。"""
    target, configured, max_tokens, timeout, budget_seconds = _configured_endpoints(
        settings, allow_overseas=allow_overseas, tier=tier
    )
    enable_thinking = bool(getattr(settings, "llm_enable_thinking", False))
    entries: list[tuple[object, Model]] = []
    for item in configured:
        _add(
            entries,
            endpoint_id=item["endpoint_id"],
            label=item["label"],
            base_url=item["base_url"],
            api_key=item["api_key"],
            model_id=item["model_id"],
            max_tokens=max_tokens,
            timeout=timeout,
            budget_seconds=budget_seconds,
            enable_thinking=enable_thinking,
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


def resolve_primary_endpoint(
    settings: Any, *, allow_overseas: bool = True, tier: str = "fast"
) -> ModelEndpoint:
    """解析首个可用模型通道端点；未配置任何凭据时显式失败。"""
    _, configured, _, timeout, _ = _configured_endpoints(
        settings, allow_overseas=allow_overseas, tier=tier
    )
    if not configured:
        raise RuntimeError("未配置可用的大模型通道")
    first = configured[0]
    return ModelEndpoint(
        provider_id=first["endpoint_id"],
        base_url=first["base_url"].rstrip("/"),
        api_key=first["api_key"],
        model_id=first["model_id"],
        timeout=timeout,
    )


def build_default_models(
    settings: Any, *, allow_overseas: bool = True, tier: str = "fast"
) -> Models:
    """构造注册了默认回退链的 Models。"""
    models = Models()
    models.register(build_default_fallback(settings, allow_overseas=allow_overseas, tier=tier))
    return models


__all__ = ["build_default_fallback", "build_default_models", "resolve_primary_endpoint"]
