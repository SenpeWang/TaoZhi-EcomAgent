"""淘智 AI 大模型服务客户端。

统一集成百炼（首选）与商汤国内/海外、Dots 多通道容灾路由中间件、并发控制与结构化解析。
严格遵循 Google Python Style 规范。
"""

from __future__ import annotations


import time
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Type, Union

import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import JsonOutputParser
from langchain_openai import ChatOpenAI
from openinference.semconv.trace import SpanAttributes
from pydantic import BaseModel

from ...config import Settings, get_settings
from opentelemetry.trace import StatusCode
from ..observability.tracing import node_span, record_diagnostic
from taozhi.domain.observability import get_active_usage, record_llm_call, record_llm_error
from taozhi.domain.prompt_harness import PromptPlan
from .adaptive import get_adaptive_limiter
from .deadline import ModelDeadlineExceeded, model_call_deadline, remaining_call_seconds
from .parsers import _JSON_RULES, clean_model_output, get_pydantic_parser
from .router import (
    _PREFERRED_ENDPOINT,
    CircuitBreakerRegistry,
    ModelEndpoint,
    build_model_endpoints,
    get_active_route_recorder,
    get_circuit_registry,
)

from .usage import extract_usage
from .text_stream import OutputDeliveryError, collect_stream, stream_answer

Message = Union[str, BaseMessage, Dict[str, str]]


class ModelTier(str, Enum):
    """模型调用层级（模型名按通道解析，首选通道为百炼 DeepSeek V4.1 Flash）。"""

    FAST = "fast"
    STRONG = "strong"
    VISION = "vision"




def _retry_after_seconds(exc: Exception) -> Optional[float]:
    """从 429 异常读取 Retry-After 秒数；缺失时返回 None。"""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    try:
        value = headers.get("retry-after") or headers.get("Retry-After")
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None

class LLMClient:
    """大模型调用客户端，接入百炼首选与多通道故障转移中间件及熔断恢复机制。"""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        allow_overseas: bool = True,
        registry: Optional[CircuitBreakerRegistry] = None,
        on_attempt: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        """初始化客户端。

        Args:
            settings: 全局运行时配置，默认从环境获取。
            allow_overseas: 是否允许在主通道失效时自动故障转移到商汤海外端点（企业涉密资料应设为 False）。
            registry: 可选自定义熔断注册表（默认使用全局共享注册表）。
            on_attempt: 收到单次端点调用结果后的计量回调，仅传递路由元数据。
        """
        self.settings = settings or get_settings()
        self.allow_overseas = allow_overseas
        self._registry = registry or get_circuit_registry()
        self._on_attempt = on_attempt
        self._limiter = get_adaptive_limiter(self.settings.llm_max_concurrency)
        req_timeout = httpx.Timeout(float(self.settings.llm_timeout or 90), connect=8.0)
        self._http_by_trust_env: Dict[bool, httpx.Client] = {
            False: httpx.Client(trust_env=False, timeout=req_timeout),
            True: httpx.Client(trust_env=True, timeout=req_timeout),
        }
        self._async_http_by_trust_env: Dict[bool, httpx.AsyncClient] = {
            False: httpx.AsyncClient(trust_env=False, timeout=req_timeout),
            True: httpx.AsyncClient(trust_env=True, timeout=req_timeout),
        }
        self.last_route_events: List[Dict[str, Any]] = []

    def _model_for_tier(self, tier: ModelTier, override_model: str = "") -> str:
        """统一模型名解析：优先使用调用层级配置，缺省回落主模型名。"""
        cfg = self.settings
        if override_model:
            return override_model
        mapped = {
            ModelTier.FAST: cfg.llm_fast_model,
            ModelTier.STRONG: cfg.llm_strong_model,
            ModelTier.VISION: cfg.llm_vision_model,
        }.get(tier, "")
        return mapped or cfg.model or "sensenova-6.8-flash"

    def _client_for_endpoint(self, ep: ModelEndpoint, timeout_seconds: float) -> ChatOpenAI:
        """为指定端点构建一次尝试专用客户端：独立网络策略、独立超时且不做 SDK 重试。

        Args:
            ep: 模型端点。
            timeout_seconds: 本次尝试可用的网络超时秒数。

        Returns:
            绑定本次尝试超时的模型客户端。
        """
        cfg = self.settings
        direct = cfg.llm_direct_connection if ep.direct_connection is None else ep.direct_connection
        trust_env = not bool(direct)
        return ChatOpenAI(
            base_url=ep.base_url,
            api_key=ep.api_key,
            model=ep.model or self._model_for_tier(ModelTier.FAST),
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
            timeout=max(0.05, float(timeout_seconds)),
            max_retries=cfg.llm_max_retries,
            http_client=self._http_by_trust_env[trust_env],
            http_async_client=self._async_http_by_trust_env[trust_env],
        )

    @staticmethod
    def _to_messages(payload: Union[str, List[Message]]) -> List[BaseMessage]:
        """把字符串或消息字典列表统一转换为 LangChain 消息对象。

        Args:
            payload: 纯文本提示词，或含 role/content 字段的消息字典、BaseMessage 列表。

        Returns:
            按输入顺序排列的 SystemMessage/AIMessage/HumanMessage 列表。
        """
        if isinstance(payload, str):
            return [HumanMessage(content=payload)]
        msgs: List[BaseMessage] = []
        for item in payload:
            if isinstance(item, BaseMessage):
                msgs.append(item)
            elif isinstance(item, dict):
                role = item.get("role", "user")
                content = item.get("content", "")
                if role == "system":
                    msgs.append(SystemMessage(content=content))
                elif role == "assistant":
                    msgs.append(AIMessage(content=content))
                else:
                    msgs.append(HumanMessage(content=content))
            else:
                msgs.append(HumanMessage(content=str(item)))
        return msgs

    def _record_route(self, event: Dict[str, Any]) -> None:
        """记录一次模型通道调用事件，并同步给审计收集器与外部回调。

        Args:
            event: 单次调用事件，含 endpoint_id、outcome、latency_ms 等字段。
        """
        event["started_at"] = time.time() - event["latency_ms"] / 1000
        self.last_route_events.append(event)
        if len(self.last_route_events) > 20:
            self.last_route_events = self.last_route_events[-20:]
        recorder = get_active_route_recorder()
        if recorder is not None:
            recorder.record(event)
        if self._on_attempt is not None:
            try:
                self._on_attempt(event)
            except Exception as exc:
                record_diagnostic("storage.write", "skipped", exc)

    def _on_invoke_success(
        self,
        ep: ModelEndpoint,
        tier: ModelTier,
        usage: Dict[str, int],
        elapsed_s: float,
        *,
        failover: bool,
        reason: str,
    ) -> None:
        """登记一次成功的模型调用：计入指标、恢复熔断状态并写入路由事件。

        Args:
            ep: 实际命中的模型端点。
            tier: 本次请求使用的模型层级。
            usage: 本次调用的 token 用量。
            elapsed_s: 本次调用耗时（秒）。
            failover: 是否由故障转移触发。
            reason: 路由或转移原因。
        """
        latency_ms = int(elapsed_s * 1000)
        record_llm_call(
            tier.value,
            elapsed_s,
            usage["prompt_tokens"],
            usage["completion_tokens"],
            failover=failover,
        )
        self._registry.record_success(ep)
        self._limiter.on_success()
        self._record_route(
            {
                "endpoint_id": ep.endpoint_id,
                "label": ep.label,
                "region": ep.region,
                "model": ep.model,
                "outcome": "ok",
                "reason": reason,
                "latency_ms": latency_ms,
                "prompt_tokens": usage["prompt_tokens"],
                "completion_tokens": usage["completion_tokens"],
                "failover": failover,
            }
        )

    def chat(
        self,
        prompt: Union[str, List[Message]],
        tier: ModelTier = ModelTier.FAST,
        system: str = "",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        _empty_retry: int = 0,
        allow_overseas: Optional[bool] = None,
        _deadline: Optional[float] = None,
        *,
        on_delta: Optional[Callable[[str], None]] = None,
        on_reset: Optional[Callable[[], None]] = None,
    ) -> str:
        """执行对话请求：优先选用健康商汤通道，失效时立即熔断并故障转移。

        Args:
            prompt: 提示词或消息列表。
            tier: 模型调用层级。
            system: 系统提示词。
            temperature: 采样温度。
            max_tokens: 最大生成 Token 数（显式传入时按调用方上限控制，不再被强拉高至 2048）。
            _empty_retry: 空回复内部重试计数器。
            _deadline: 内部使用的绝对截止时刻，供空正文重试复用同一调用预算。
            allow_overseas: 可选覆盖是否允许转移至商汤海外版。
            on_delta: 从模型实时读取并交付可展示的正文。
            on_reset: 已输出文字的通道中断时撤回该次尝试的草稿。

        Returns:
            str: 模型生成的答复文本。
        """
        if (on_delta is None) != (on_reset is None):
            raise ValueError("流式正文和草稿重置回调须同时提供")
        messages = self._to_messages(prompt)
        if system:
            messages = [SystemMessage(content=system)] + messages

        effective_overseas = self.allow_overseas if allow_overseas is None else allow_overseas
        if max_tokens is not None:
            output_token_limit = max(96, min(int(max_tokens), self.settings.llm_output_cap))
        else:
            output_token_limit = max(2048, min(self.settings.llm_max_tokens, self.settings.llm_output_cap))
        sampling_temperature = temperature if temperature is not None else self.settings.llm_temperature

        endpoints = build_model_endpoints(self.settings)
        preferred_endpoint_id = _PREFERRED_ENDPOINT.get()
        candidates = self._registry.select_candidates(
            endpoints,
            allow_overseas=effective_overseas,
            preferred_endpoint_id=preferred_endpoint_id,
        )

        if not candidates:
            fallback_endpoint = ModelEndpoint(
                endpoint_id="model_default",
                label="商汤默认通道",
                region="domestic",
                base_url=self.settings.base_url,
                api_key=self.settings.api_key or "",
                model=self._model_for_tier(tier),
                direct_connection=self.settings.llm_direct_connection,
            )
            candidates = [fallback_endpoint]

        call_deadline = _deadline if _deadline is not None else model_call_deadline(
            float(self.settings.llm_call_budget_seconds)
        )
        retry_empty = False
        last_error: Optional[Exception] = None
        with self._limiter.slot(timeout=max(0.0, remaining_call_seconds(call_deadline))):
            result: Optional[AIMessage] = None
            for endpoint_index, endpoint in enumerate(candidates):
                retried_endpoint = False
                while True:
                    remaining = remaining_call_seconds(call_deadline)
                    if remaining <= 0:
                        raise ModelDeadlineExceeded("模型调用预算耗尽") from last_error
                    attempt_started_at = time.perf_counter()
                    retry = False
                    model_attributes = {
                        "llm.endpoint_id": endpoint.endpoint_id,
                        SpanAttributes.LLM_MODEL_NAME: endpoint.model or self._model_for_tier(tier),
                    }
                    with node_span("llm.chat", "LLM", model_attributes) as span:
                        try:
                            model_client = self._client_for_endpoint(
                                endpoint, min(remaining, float(self.settings.llm_timeout))
                            )
                            bound = model_client.bind(
                                temperature=sampling_temperature, max_tokens=output_token_limit,
                            )
                            stream = bound.stream(messages, stream_usage=True)
                            if on_delta is not None and on_reset is not None:
                                result = stream_answer(stream, on_delta, on_reset, deadline=call_deadline)
                            else:
                                result = collect_stream(stream, deadline=call_deadline)
                            usage = extract_usage(result)
                            if span is not None:
                                span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_PROMPT, usage["prompt_tokens"])
                                span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_COMPLETION, usage["completion_tokens"])
                                span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_TOTAL, usage["total_tokens"])
                        except OutputDeliveryError:
                            raise
                        except ModelDeadlineExceeded as exc:
                            last_error = exc
                            if span is not None:
                                span.set_attribute("error.type", type(exc).__name__)
                                span.set_status(StatusCode.ERROR)
                            self._record_route(
                                {
                                    "endpoint_id": endpoint.endpoint_id,
                                    "label": endpoint.label,
                                    "region": endpoint.region,
                                    "model": endpoint.model,
                                    "outcome": "failed",
                                    "reason": "deadline_exceeded",
                                    "latency_ms": int((time.perf_counter() - attempt_started_at) * 1000),
                                    "failover": False,
                                }
                            )
                            raise
                        except Exception as exc:
                            result = None
                            last_error = exc
                            latency_ms = int((time.perf_counter() - attempt_started_at) * 1000)
                            reason, cooldown = self._registry.classify_error(exc, self.settings)
                            if reason == "rate_limit":
                                self._limiter.on_rate_limit(_retry_after_seconds(exc))
                            self._registry.record_failure(endpoint, reason, cooldown)
                            has_next = endpoint_index < len(candidates) - 1
                            transient_failure = reason in ("rate_limit", "network_timeout", "upstream_error")
                            retry = len(candidates) == 1 and not retried_endpoint and transient_failure
                            outcome = "fallback" if has_next else "retry" if retry else "failed"
                            record_diagnostic(f"model.{reason}", outcome, exc,
                                              publish_now=False)
                            if span is not None:
                                span.set_attribute("error.type", type(exc).__name__)
                                span.set_status(StatusCode.ERROR)
                            self._record_route(
                                {
                                    "endpoint_id": endpoint.endpoint_id,
                                    "label": endpoint.label,
                                    "region": endpoint.region,
                                    "model": endpoint.model,
                                    "outcome": "failed",
                                    "reason": reason,
                                    "latency_ms": latency_ms,
                                    "failover": has_next,
                                }
                            )
                            if has_next:
                                break
                            if not retry:
                                record_llm_error(tier.value)
                                raise
                        else:
                            text = result.content if isinstance(result.content, str) else str(result.content)
                            text = text.strip() if on_delta is not None else clean_model_output(text)
                            metadata = result.response_metadata if isinstance(result.response_metadata, dict) else {}
                            truncated = str(metadata.get("finish_reason") or "") == "length"
                            if not text:
                                has_next = endpoint_index < len(candidates) - 1
                                retry_empty = (
                                    not has_next
                                    and _empty_retry < self.settings.llm_empty_retries
                                    and (output_token_limit < self.settings.llm_output_cap or truncated)
                                )
                                outcome = "fallback" if has_next else "retry" if retry_empty else "failed"
                                record_diagnostic("model.empty_output", outcome, publish_now=False)
                                self._registry.record_failure(
                                    endpoint, "empty_output", self.settings.llm_circuit_cooldown_transient,
                                )
                                self._record_route({
                                    "endpoint_id": endpoint.endpoint_id,
                                    "label": endpoint.label,
                                    "region": endpoint.region,
                                    "model": endpoint.model,
                                    "outcome": "failed",
                                    "reason": "empty_output",
                                    "latency_ms": int((time.perf_counter() - attempt_started_at) * 1000),
                                    "failover": has_next,
                                })
                                if span is not None:
                                    span.set_status(StatusCode.ERROR)
                                if has_next:
                                    result = None
                                    break
                                if not retry_empty:
                                    raise RuntimeError("模型返回空正文且没有可用的备用通道")
                            else:
                                used_failover = endpoint_index > 0
                                reason = "failover_recovered" if used_failover else "primary_ok"
                                self._on_invoke_success(
                                    endpoint, tier, usage, time.perf_counter() - attempt_started_at,
                                    failover=used_failover,
                                    reason="single_endpoint_retry_ok" if retried_endpoint else reason,
                                )
                    if retry:
                        retried_endpoint = True
                        time.sleep(0.5)
                        continue
                    break
                if result is not None:
                    break

        if result is None:
            if remaining_call_seconds(call_deadline) <= 0:
                raise ModelDeadlineExceeded("模型调用预算耗尽") from last_error
            raise RuntimeError("所有模型通道均不可用")

        if retry_empty:
            return self.chat(
                prompt,
                tier=tier,
                system=system,
                temperature=temperature,
                max_tokens=min(self.settings.llm_output_cap, output_token_limit * 3),
                _empty_retry=_empty_retry + 1,
                allow_overseas=allow_overseas,
                on_delta=on_delta,
                on_reset=on_reset,
                _deadline=call_deadline,
            )
        return text

    def chat_json(
        self,
        prompt: str,
        schema: Optional[Type[BaseModel]] = None,
        schema_hint: str = "",
        tier: ModelTier = ModelTier.FAST,
        system: str = "",
        retries: int = 3,
        default: Any = None,
        expect: str = "object",
        max_tokens: Optional[int] = None,
        allow_overseas: Optional[bool] = None,
    ) -> Any:
        """请求模型返回结构化 JSON 数据，自动执行 Pydantic 校验与重试。

        Args:
            prompt: 输入指令提示词。
            schema: 可选的 Pydantic 数据规范类。
            schema_hint: 格式提示说明。
            tier: 模型分级。
            system: 系统角色指令。
            retries: 解析失败重试次数。
            default: 终态兜底值。
            expect: 预期结构类型 ("object" 或 "array")。
            max_tokens: 最大 Token 预算。
            allow_overseas: 可选覆盖是否允许转移至商汤海外版。

        Returns:
            Any: 解析并校验后的字典或列表对象。
        """
        parser = get_pydantic_parser(schema)
        hint = schema_hint or (parser.get_format_instructions() if parser is not None else "")
        static_system = "\n\n".join(part for part in (system or "你是严谨的电商业务结构化信息抽取引擎。", hint, _JSON_RULES) if part)
        last_raw = ""

        for attempt in range(retries):
            acc = get_active_usage()
            if acc is not None:
                acc.add_json_attempt(is_retry=(attempt > 0))
            outcome = "retry" if attempt + 1 < retries else "fallback"
            try:
                raw = self.chat(
                    prompt
                    if attempt == 0
                    else f"{prompt}\n\n上一次输出无法解析为合法 JSON：\n{last_raw[:400]}\n请严格重新输出规范 JSON。",
                    tier=tier,
                    system=static_system,
                    allow_overseas=allow_overseas,
                    **({"max_tokens": min(
                        self.settings.llm_output_cap,
                        max(int(max_tokens), 1024) * (attempt + 1),
                    )} if max_tokens else {}),
                )
            except ModelDeadlineExceeded:
                raise
            except Exception as exc:
                with node_span("llm.structured_output", "CHAIN"):
                    record_diagnostic("model.structured_request", outcome, exc)
                continue
            last_raw = raw
            with node_span("llm.structured_output", "CHAIN"):
                try:
                    return parser.parse(raw) if parser is not None else JsonOutputParser().parse(raw)
                except Exception as exc:
                    record_diagnostic("model.invalid_output", outcome, exc)

        return default if default is not None else ({} if expect == "object" else [])

    def generate(self, plan: PromptPlan, *, schema: Any = None,
                 max_tokens: int | None = None) -> Any:
        """按 PromptPlan 调用模型：静态前缀进 system，动态内容进 user。"""
        if schema is not None:
            return self.chat_json(
                plan.user,
                schema=schema,
                schema_hint=plan.schema_text,
                system=plan.system_content(include_schema=False),
                max_tokens=max_tokens,
            )
        return self.chat(plan.user, system=plan.system_content(), max_tokens=max_tokens)

    def close(self) -> None:
        """关闭底层同步 HTTP 连接池。"""
        for http_client in self._http_by_trust_env.values():
            http_client.close()
