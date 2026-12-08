"""Provider 通道回落：首选通道首事件失败时切换到下一通道。"""
from __future__ import annotations

from typing import Iterator

from taozhi.domain.ai.types import AssistantMessage, Context, Model, StreamEvent, ToolCall, Usage


class FallbackProvider:
    """按顺序尝试多个 Provider，直到某通道产出非 error 首事件。"""

    def __init__(self, *, id: str, model: Model, entries: tuple[tuple[object, Model], ...]) -> None:
        """保存对外模型与 (provider, 实际模型) 通道列表。"""
        self.id = id
        self._model = model
        self._entries = entries

    def models(self) -> tuple[Model, ...]:
        """返回对外暴露的单一模型。"""
        return (self._model,)

    def complete(self, model: Model, context: Context) -> AssistantMessage:
        """按通道顺序非流式完成，首个非 error 结果返回。"""
        last_error = "all providers failed"
        for provider, actual_model in self._entries:
            try:
                if hasattr(provider, "complete"):
                    result = provider.complete(actual_model, context)
                else:
                    result = self._aggregate(provider.stream(actual_model, context))
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if result.stop_reason != "error":
                return result
            last_error = result.error or last_error
        return AssistantMessage(stop_reason="error", error=last_error)

    @staticmethod
    def _aggregate(events: Iterator[StreamEvent]) -> AssistantMessage:
        """把事件流聚合为 AssistantMessage。"""
        text: list[str] = []
        calls: list[ToolCall] = []
        usage: Usage | None = None
        error: str | None = None
        for event in events:
            if event.type == "text_delta":
                text.append(event.delta)
            elif event.type == "tool_call" and event.tool_call is not None:
                calls.append(event.tool_call)
            elif event.type == "error":
                error = event.error or "provider error"
            elif event.type == "done":
                usage = event.usage or usage
                error = event.error or error
        return AssistantMessage(
            content="".join(text),
            tool_calls=tuple(calls),
            stop_reason="error" if error else ("tool_calls" if calls else "stop"),
            usage=usage,
            error=error,
        )

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """依次尝试通道；全部失败时返回最后一个 error。"""
        last_error = "all providers failed"
        for provider, actual_model in self._entries:
            try:
                iterator = provider.stream(actual_model, context)
                first = next(iterator, None)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if first is None:
                continue
            if first.type == "error":
                last_error = first.error or last_error
                continue
            yield first
            yield from iterator
            return
        yield StreamEvent(type="error", error=last_error)
        yield StreamEvent(type="done", error=last_error)


__all__ = ["FallbackProvider"]