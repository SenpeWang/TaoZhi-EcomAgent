"""把 AI Models 适配为 ModelRuntime 端口。"""
from __future__ import annotations

from contextlib import contextmanager
import json
import time
from typing import Any, Iterator

from taozhi.domain.ai.provider import AgentModelSession
from taozhi.domain.ai.types import Context, Model, StreamEvent, UserMessage
from taozhi.domain.observability import record_llm_call
from taozhi.domain.interfaces.model_runtime import ModelClient, ModelRuntime
from taozhi.infrastructure.ai.catalog import build_default_models
from taozhi.infrastructure.observability.tracing import node_span
from openinference.semconv.trace import SpanAttributes

from taozhi import config as taozhi_config

_JSON_RULES = """【输出格式要求】只输出一个严格 JSON 对象，不要解释、围栏或注释。"""


def _parse_json(raw: str, schema: Any) -> Any:
    """清洗并解析模型 JSON。"""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rsplit("```", 1)[0]
    data = json.loads(text)
    if schema is not None and hasattr(schema, "model_validate"):
        return schema.model_validate(data)
    return data


class AiModelClient(ModelClient):
    """基于 AI Models 的 ModelClient 适配器。"""

    def __init__(self, models: Any, model: Model, *, on_attempt: Any = None) -> None:
        """保存 Models、默认模型与回调。"""
        self._models = models
        self._model = model
        self._on_attempt = on_attempt

    def chat(self, prompt: str, *, tier: Any = "fast", system: str = "",
             max_tokens: int | None = None, allow_overseas: bool | None = None,
             on_delta: Any = None, on_reset: Any = None) -> str:
        """调用模型并返回正文；支持文本流回调。"""
        started = time.monotonic()
        context = Context(system_prompt=system, messages=(UserMessage(content=str(prompt)),))
        usage = None
        with node_span("llm.chat", "LLM", {SpanAttributes.LLM_MODEL_NAME: self._model.id}) as span:
            if on_delta is not None:
                parts: list[str] = []
                for event in self._models.stream(self._model, context):
                    if event.type == "text_delta":
                        parts.append(event.delta)
                        on_delta(event.delta)
                    elif event.type == "error":
                        raise RuntimeError(event.error or "模型调用失败")
                    elif event.type == "done" and event.usage is not None:
                        usage = event.usage
                text = "".join(parts)
            else:
                result = self._models.complete(self._model, context)
                if result.stop_reason == "error":
                    raise RuntimeError(result.error or "模型调用失败")
                text = result.content
                usage = result.usage
            if usage is not None:
                if span is not None:
                    span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_PROMPT, usage.input_tokens)
                    span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_COMPLETION, usage.output_tokens)
                    span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_TOTAL,
                                       usage.total_tokens or usage.input_tokens + usage.output_tokens)
                record_llm_call(str(tier), time.monotonic() - started, usage.input_tokens, usage.output_tokens)
            return text

    def chat_json(self, prompt: str, *, schema: Any = None, schema_hint: str = "",
                  tier: Any = "fast", system: str = "", retries: int = 3,
                  default: Any = None, expect: str = "object", max_tokens: int | None = None,
                  allow_overseas: bool | None = None) -> Any:
        """调用模型并解析结构化 JSON。"""
        hint = schema_hint or (json.dumps(schema.model_json_schema(), ensure_ascii=False)
                              if schema is not None and hasattr(schema, "model_json_schema") else "")
        guidance = f"{system}\n\n{_JSON_RULES}\n字段结构：{hint}" if hint else f"{system}\n\n{_JSON_RULES}"
        last_error: Exception | None = None
        for _ in range(max(1, int(retries))):
            raw = self.chat(prompt, tier=tier, system=guidance, max_tokens=max_tokens)
            try:
                return _parse_json(raw, schema)
            except Exception as exc:
                last_error = exc
        if default is not None:
            return default
        raise RuntimeError(f"模型连续 {retries} 次未返回合法 JSON：{type(last_error).__name__}") from last_error

    def close(self) -> None:
        """无连接需要关闭。"""
        return None

    def __enter__(self) -> "AiModelClient":
        """进入上下文。"""
        return self

    def __exit__(self, *args: Any) -> bool:
        """退出上下文。"""
        return False


class AiAgentModelSession(AgentModelSession):
    """基于 AI Models 的原生工具调用会话。"""

    def __init__(self, models: Any, model: Model) -> None:
        """保存 Models 与默认模型。"""
        self._models = models
        self._model = model

    @property
    def model(self) -> Model:
        """返回本次运行使用的默认模型。"""
        return self._model

    def stream(self, context: Context) -> Iterator[StreamEvent]:
        """返回归一化事件流，并记录 LLM span 与 token 用量。"""
        started = time.monotonic()
        usage: Any = None
        with node_span("llm.chat", "LLM",
                       {SpanAttributes.LLM_MODEL_NAME: self._model.id}) as span:
            try:
                for event in self._models.stream(self._model, context):
                    if event.type == "done" and event.usage is not None:
                        usage = event.usage
                    yield event
            finally:
                if usage is not None:
                    if span is not None:
                        span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_PROMPT,
                                           usage.input_tokens)
                        span.set_attribute(SpanAttributes.LLM_TOKEN_COUNT_COMPLETION,
                                           usage.output_tokens)
                        span.set_attribute(
                            SpanAttributes.LLM_TOKEN_COUNT_TOTAL,
                            usage.total_tokens or usage.input_tokens + usage.output_tokens,
                        )
                    record_llm_call("fast", time.monotonic() - started,
                                    usage.input_tokens, usage.output_tokens)


class AiModelRuntime(ModelRuntime):
    """基于 AI Models 的模型运行期。"""

    @contextmanager
    def client(self, *, on_attempt: Any = None, settings: Any = None,
               allow_overseas: bool = True) -> Iterator[ModelClient]:
        """打开模型客户端。"""
        current = settings or taozhi_config.get_settings()
        models = build_default_models(current, allow_overseas=allow_overseas)
        candidates = models.list_models()
        model = next((item for item in candidates if item.provider == "taozhi"), candidates[0])
        yield AiModelClient(models, model, on_attempt=on_attempt)

    @contextmanager
    def agent_client(self, *, settings: Any = None,
                     allow_overseas: bool = True) -> Iterator[AgentModelSession]:
        """打开原生工具调用模型会话。"""
        current = settings or taozhi_config.get_settings()
        models = build_default_models(current, allow_overseas=allow_overseas)
        candidates = models.list_models()
        model = next((item for item in candidates if item.provider == "taozhi"), candidates[0])
        yield AiAgentModelSession(models, model)


def configure_default_model_runtime() -> None:
    """把 AI Models 运行期注入领域端口。"""
    from taozhi.domain.interfaces.model_runtime import configure_model_runtime

    configure_model_runtime(AiModelRuntime())
