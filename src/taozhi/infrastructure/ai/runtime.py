"""把 AI Models 适配为 ModelRuntime 端口。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from openinference.semconv.trace import SpanAttributes
from opentelemetry.trace import StatusCode

from taozhi import config as taozhi_config
from taozhi.domain.ai.json_parse import parse_model_json
from taozhi.domain.ai.provider import AgentModelSession
from taozhi.domain.ai.types import Context, Model, UserMessage
from taozhi.domain.interfaces.model_runtime import ModelClient, ModelRuntime
from taozhi.domain.observability import get_active_usage, record_llm_call, record_llm_error
from taozhi.infrastructure.ai.catalog import build_default_models
from taozhi.infrastructure.observability.tracing import node_span

_JSON_RULES = """【输出格式要求】只输出一个严格 JSON 对象，不要解释、围栏或注释。"""


def tier_name(tier: Any) -> str:
    """把 ModelTier 枚举或字符串归一化为小写计费档位名。"""
    return str(tier.value if hasattr(tier, "value") else tier)


def resolve_default_model(
    settings: Any,
    *,
    allow_overseas: bool = True,
    tier: Any = "fast",
) -> tuple[Any, Model]:
    """按运行配置与模型档位构建默认模型注册表并选出主模型。"""
    models = build_default_models(settings, allow_overseas=allow_overseas, tier=tier_name(tier))
    candidates = models.list_models()
    model = next((item for item in candidates if item.provider == "taozhi"), candidates[0])
    return models, model


def record_llm_span(
    span: Any,
    *,
    tier: str,
    elapsed_seconds: float,
    usage: Any,
    failed: bool,
    failover: bool = False,
) -> None:
    """回填 LLM span 属性与观测计数器。"""
    if usage is not None and span is not None:
        span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_PROMPT, usage.input_tokens)
        span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_COMPLETION, usage.output_tokens)
        span.set_attribute(
            SpanAttributes.LLM_TOKEN_COUNT_TOTAL,
            usage.total_tokens or usage.input_tokens + usage.output_tokens,
        )
    if failed:
        if span is not None:
            span.set_status(StatusCode.ERROR)
        record_llm_error(tier)
        return
    prompt_tokens = usage.input_tokens if usage is not None else 0
    completion_tokens = usage.output_tokens if usage is not None else 0
    record_llm_call(tier, elapsed_seconds, prompt_tokens, completion_tokens, failover=failover)


class AiModelClient(ModelClient):
    """基于 AI Models 的 ModelClient 适配器。"""

    def __init__(
        self,
        models: Any,
        model: Model,
        *,
        on_attempt: Any = None,
        settings: Any = None,
        allow_overseas: bool = True,
        tier: Any = "fast",
    ) -> None:
        """保存 Models、默认模型、运行配置、档位与尝试回调。"""
        self._models = models
        self._model = model
        self._on_attempt = on_attempt
        self._settings = settings
        self._allow_overseas = bool(allow_overseas)
        self._tier = tier_name(tier)
        self._lock = threading.Lock()
        self._resolved_cache: dict[tuple[bool, str], tuple[Any, Model]] = {
            (self._allow_overseas, self._tier): (models, model)
        }

    def _select_models(self, allow_overseas: bool | None, tier: Any = None) -> tuple[Any, Model]:
        """按调用方海外开关与模型档位选择目标注册表与模型。"""
        effective_overseas = (
            self._allow_overseas if allow_overseas is None else bool(allow_overseas)
        )
        effective_tier = tier_name(tier) if tier is not None else self._tier
        key = (effective_overseas, effective_tier)
        with self._lock:
            cached = self._resolved_cache.get(key)
        if cached is not None:
            return cached
        if self._settings is not None:
            resolved = resolve_default_model(
                self._settings, allow_overseas=effective_overseas, tier=effective_tier
            )
            with self._lock:
                self._resolved_cache[key] = resolved
            return resolved
        return self._models, self._model

    def chat(
        self,
        prompt: str,
        *,
        tier: Any = "fast",
        system: str = "",
        max_tokens: int | None = None,
        allow_overseas: bool | None = None,
        on_delta: Any = None,
        on_reset: Any = None,
    ) -> str:
        """调用模型并返回正文；支持文本流回调与失败撤回。"""
        started_at = time.time()
        started = time.monotonic()
        tier_label = tier_name(tier)
        models, model = self._select_models(allow_overseas, tier=tier)
        context = Context(
            system_prompt=system,
            messages=(UserMessage(content=str(prompt)),),
            max_tokens=max_tokens,
            allow_overseas=allow_overseas,
        )
        usage = None
        failover = False
        failed = False
        emitted = False
        with node_span("llm.chat", "LLM", {SpanAttributes.LLM_MODEL_NAME: model.id}) as span:
            try:
                if on_delta is not None:
                    parts: list[str] = []
                    for event in models.stream(model, context):
                        if event.type == "text_delta":
                            emitted = True
                            parts.append(event.delta)
                            on_delta(event.delta)
                        elif event.type == "error":
                            raise RuntimeError(event.error or "模型调用失败")
                        elif event.type == "done":
                            if event.usage is not None:
                                usage = event.usage
                            failover = bool(getattr(event, "failover", False))
                    text = "".join(parts)
                else:
                    result = models.complete(model, context)
                    usage = result.usage
                    failover = bool(getattr(result, "failover", False))
                    if result.stop_reason == "error":
                        raise RuntimeError(result.error or "模型调用失败")
                    text = result.content
                return text
            except Exception:
                failed = True
                if emitted and on_reset is not None:
                    try:
                        on_reset()
                    except Exception:
                        pass
                raise
            finally:
                elapsed_s = time.monotonic() - started
                record_llm_span(
                    span,
                    tier=tier_label,
                    elapsed_seconds=elapsed_s,
                    usage=usage,
                    failed=failed,
                    failover=failover,
                )
                if self._on_attempt is not None:
                    self._on_attempt(
                        {
                            "latency_ms": int(elapsed_s * 1000),
                            "prompt_tokens": usage.input_tokens if usage is not None else 0,
                            "completion_tokens": usage.output_tokens if usage is not None else 0,
                            "outcome": "failed" if failed else "ok",
                            "started_at": started_at,
                        }
                    )

    def chat_json(
        self,
        prompt: str,
        *,
        schema: Any = None,
        schema_hint: str = "",
        tier: Any = "fast",
        system: str = "",
        retries: int = 3,
        default: Any = None,
        max_tokens: int | None = None,
        allow_overseas: bool | None = None,
    ) -> Any:
        """调用模型并解析结构化 JSON。"""
        hint = schema_hint or (
            json.dumps(schema.model_json_schema(), ensure_ascii=False)
            if schema is not None and hasattr(schema, "model_json_schema")
            else ""
        )
        guidance = (
            f"{system}\n\n{_JSON_RULES}\n字段结构：{hint}" if hint else f"{system}\n\n{_JSON_RULES}"
        )
        last_error: Exception | None = None
        for attempt in range(max(1, int(retries))):
            raw = self.chat(
                prompt,
                tier=tier,
                system=guidance,
                max_tokens=max_tokens,
                allow_overseas=allow_overseas,
            )
            acc = get_active_usage()
            if acc is not None:
                acc.add_json_attempt(is_retry=attempt > 0)
            try:
                return parse_model_json(raw, schema)
            except Exception as exc:
                last_error = exc
        if default is not None:
            return default
        raise RuntimeError(
            f"模型连续 {retries} 次未返回合法 JSON：{type(last_error).__name__}"
        ) from last_error

    def close(self) -> None:
        """无连接需要关闭。"""
        return None

    def __enter__(self) -> AiModelClient:
        """进入上下文。"""
        return self

    def __exit__(self, *args: Any) -> bool:
        """退出上下文。"""
        return False


class AiAgentModelSession(AgentModelSession):
    """基于 AI Models 的原生工具调用会话。"""

    def __init__(
        self, models: Any, model: Model, *, tier: str = "fast", on_attempt: Any = None
    ) -> None:
        """保存 Models、默认模型、计费档位与尝试回调。"""
        self._models = models
        self._model = model
        self._tier = tier_name(tier)
        self._on_attempt = on_attempt

    @property
    def model(self) -> Model:
        """返回本次运行使用的默认模型。"""
        return self._model

    def stream(self, context: Context) -> Iterator[Any]:
        """返回归一化事件流，并记录 LLM span、token 用量与模型调用账本。"""
        started_at = time.time()
        started = time.monotonic()
        usage: Any = None
        failover = False
        failed = False
        with node_span("llm.chat", "LLM", {SpanAttributes.LLM_MODEL_NAME: self._model.id}) as span:
            try:
                for event in self._models.stream(self._model, context):
                    if event.type == "error":
                        failed = True
                    elif event.type == "done":
                        if event.usage is not None:
                            usage = event.usage
                        if event.error:
                            failed = True
                        failover = bool(getattr(event, "failover", False))
                    yield event
            except Exception:
                failed = True
                raise
            finally:
                elapsed_s = time.monotonic() - started
                record_llm_span(
                    span,
                    tier=self._tier,
                    elapsed_seconds=elapsed_s,
                    usage=usage,
                    failed=failed,
                    failover=failover,
                )
                if self._on_attempt is not None:
                    self._on_attempt(
                        {
                            "latency_ms": int(elapsed_s * 1000),
                            "prompt_tokens": usage.input_tokens if usage is not None else 0,
                            "completion_tokens": usage.output_tokens if usage is not None else 0,
                            "outcome": "failed" if failed else "ok",
                            "started_at": started_at,
                        }
                    )


class AiModelRuntime(ModelRuntime):
    """基于 AI Models 的模型运行期。"""

    @contextmanager
    def client(
        self,
        *,
        on_attempt: Any = None,
        settings: Any = None,
        allow_overseas: bool = True,
        tier: Any = "fast",
    ) -> Iterator[ModelClient]:
        """打开模型客户端。"""
        current = settings or taozhi_config.get_settings()
        models, model = resolve_default_model(current, allow_overseas=allow_overseas, tier=tier)
        yield AiModelClient(
            models,
            model,
            on_attempt=on_attempt,
            settings=current,
            allow_overseas=allow_overseas,
            tier=tier_name(tier),
        )

    @contextmanager
    def agent_client(
        self,
        *,
        settings: Any = None,
        allow_overseas: bool = True,
        tier: Any = "fast",
        on_attempt: Any = None,
    ) -> Iterator[AgentModelSession]:
        """打开原生工具调用模型会话。"""
        current = settings or taozhi_config.get_settings()
        models, model = resolve_default_model(current, allow_overseas=allow_overseas, tier=tier)
        yield AiAgentModelSession(models, model, tier=tier_name(tier), on_attempt=on_attempt)

    def resolve_endpoint(
        self,
        *,
        tier: Any = "fast",
        allow_overseas: bool = True,
        settings: Any = None,
    ) -> Any:
        """解析首个可用模型通道端点供需要直连端点的评测适配器使用。"""
        from taozhi.infrastructure.ai.catalog import resolve_primary_endpoint

        current = settings or taozhi_config.get_settings()
        return resolve_primary_endpoint(
            current, allow_overseas=allow_overseas, tier=tier_name(tier)
        )


def configure_default_model_runtime() -> None:
    """把 AI Models 运行期注入领域端口。"""
    from taozhi.domain.interfaces.model_runtime import configure_model_runtime

    configure_model_runtime(AiModelRuntime())
