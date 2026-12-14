"""模型注册表：Provider 注册、模型查询、stream 与 complete。"""

from __future__ import annotations

from collections.abc import Iterator

from taozhi.domain.ai.provider import Provider
from taozhi.domain.ai.types import AssistantMessage, Context, Model, StreamEvent, Usage


class ModelNotFound(LookupError):
    """请求的模型或 Provider 不存在。"""


class Models:
    """Provider 与模型目录的唯一运行时注册表。"""

    def __init__(self) -> None:
        """创建空注册表。"""
        self._providers: dict[str, Provider] = {}
        self._models: dict[tuple[str, str], Model] = {}

    def register(self, provider: Provider) -> None:
        """注册 Provider；同 id 覆盖旧 Provider。"""
        self._providers[provider.id] = provider
        for model in provider.models():
            self._models[(model.provider, model.id)] = model

    def get_model(self, provider_id: str, model_id: str) -> Model:
        """按 provider/model 查询模型。"""
        model = self._models.get((provider_id, model_id))
        if model is None:
            raise ModelNotFound(f"模型不存在：{provider_id}/{model_id}")
        return model

    def list_models(self) -> tuple[Model, ...]:
        """返回全部已注册模型，按 provider/id 排序。"""
        return tuple(self._models[key] for key in sorted(self._models))

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """调用模型对应 Provider 的事件流。"""
        provider = self._providers.get(model.provider)
        if provider is None:
            raise ModelNotFound(f"Provider 不存在：{model.provider}")
        return provider.stream(model, context)

    def complete(self, model: Model, context: Context) -> AssistantMessage:
        """优先使用 Provider 一次完成；否则消费事件流聚合。"""
        provider = self._providers.get(model.provider)
        if provider is not None and hasattr(provider, "complete"):
            return provider.complete(model, context)
        text_parts: list[str] = []
        tool_calls = []
        usage: Usage | None = None
        stop_reason = "stop"
        error: str | None = None
        try:
            for event in self.stream(model, context):
                if event.type == "text_delta":
                    text_parts.append(event.delta)
                elif event.type == "tool_call" and event.tool_call is not None:
                    tool_calls.append(event.tool_call)
                elif event.type == "error":
                    stop_reason = "error"
                    error = event.error or "provider error"
                elif event.type in ("done", "end"):
                    if event.usage is not None:
                        usage = event.usage
                    if event.error:
                        stop_reason = "error"
                        error = event.error
        except Exception as exc:
            return AssistantMessage(
                content="".join(text_parts),
                tool_calls=tuple(tool_calls),
                stop_reason="error",
                usage=usage,
                error=f"{type(exc).__name__}: {exc}",
            )
        if tool_calls and stop_reason == "stop":
            stop_reason = "tool_calls"
        return AssistantMessage(
            content="".join(text_parts),
            tool_calls=tuple(tool_calls),
            stop_reason=stop_reason,
            usage=usage,
            error=error,
        )


__all__ = ["ModelNotFound", "Models"]
