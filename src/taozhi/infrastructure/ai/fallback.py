"""Provider 通道回落：首选通道首事件失败时切换到下一通道。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

from taozhi.domain.ai.types import AssistantMessage, Context, Model, StreamEvent, ToolCall, Usage

from .deadline import model_call_deadline, remaining_call_seconds


def _expired(deadline: float | None) -> bool:
    """判断墙钟截止时刻是否已过。

    Args:
        deadline: monotonic 截止时刻。

    Returns:
        是否已过期。
    """
    return deadline is not None and remaining_call_seconds(deadline) <= 0


def _close_stream(events: Iterator[StreamEvent]) -> None:
    """尽力关闭底层事件迭代器，避免遗留连接。

    Args:
        events: 事件迭代器。
    """
    close = getattr(events, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            return


class FallbackProvider:
    """按顺序尝试多个 Provider，直到某通道产出非 error 首事件。"""

    def __init__(
        self,
        *,
        id: str,
        model: Model,
        entries: tuple[tuple[object, Model], ...],
        budget_seconds: float = 180.0,
    ) -> None:
        """保存对外模型、(provider, 实际模型) 通道列表与单次调用墙钟预算。"""
        self.id = id
        self._model = model
        self._entries = entries
        self._budget_seconds = float(budget_seconds)

    def _deadline(self) -> float | None:
        """返回本次调用的墙钟截止时刻：单次预算与运行剩余预算取较小值。

        Returns:
            monotonic 截止时刻；预算非正时返回 None。
        """
        if self._budget_seconds <= 0:
            return None
        return model_call_deadline(self._budget_seconds)

    def _budget_error(self) -> str:
        """返回预算耗尽的统一错误文案。

        Returns:
            错误说明。
        """
        return f"模型调用超出预算 {self._budget_seconds:.0f}s"

    def models(self) -> tuple[Model, ...]:
        """返回对外暴露的单一模型。"""
        return (self._model,)

    def complete(self, model: Model, context: Context) -> AssistantMessage:
        """按通道顺序非流式完成，首个非 error 结果返回，全程受墙钟预算约束。"""
        last_error = "all providers failed"
        deadline = self._deadline()
        attempt_idx = 0
        for provider, actual_model in self._entries:
            if (
                context.allow_overseas is False
                and getattr(provider, "id", "") == "sensenova_overseas"
            ):
                continue
            if _expired(deadline):
                last_error = self._budget_error()
                break
            failed_before = attempt_idx > 0
            attempt_idx += 1
            try:
                if hasattr(provider, "complete"):
                    result = provider.complete(actual_model, context)
                else:
                    result = self._aggregate(provider.stream(actual_model, context), deadline)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if result.stop_reason != "error":
                if not str(result.content or "").strip() and not result.tool_calls:
                    last_error = "模型返回空正文"
                    continue
                return replace(result, failover=True) if failed_before else result
            last_error = result.error or last_error
        return AssistantMessage(stop_reason="error", error=last_error)

    @staticmethod
    def _aggregate(
        events: Iterator[StreamEvent], deadline: float | None = None
    ) -> AssistantMessage:
        """把事件流聚合为 AssistantMessage，超预算时以 error 收尾。

        Args:
            events: Provider 事件流。
            deadline: monotonic 截止时刻。

        Returns:
            聚合后的助手消息。
        """
        text: list[str] = []
        calls: list[ToolCall] = []
        usage: Usage | None = None
        error: str | None = None
        try:
            for event in events:
                if _expired(deadline):
                    error = "模型调用超出预算"
                    break
                if event.type == "text_delta":
                    text.append(event.delta)
                elif event.type == "tool_call" and event.tool_call is not None:
                    calls.append(event.tool_call)
                elif event.type == "error":
                    error = event.error or "provider error"
                elif event.type == "done":
                    usage = event.usage or usage
                    error = event.error or error
        finally:
            _close_stream(events)
        return AssistantMessage(
            content="".join(text),
            tool_calls=tuple(calls),
            stop_reason="error" if error else ("tool_calls" if calls else "stop"),
            usage=usage,
            error=error,
        )

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """依次尝试通道；全部失败或超出墙钟预算时返回 error/done。"""
        last_error = "all providers failed"
        deadline = self._deadline()
        attempt_idx = 0
        for provider, actual_model in self._entries:
            if (
                context.allow_overseas is False
                and getattr(provider, "id", "") == "sensenova_overseas"
            ):
                continue
            if _expired(deadline):
                last_error = self._budget_error()
                break
            failed_before = attempt_idx > 0
            attempt_idx += 1
            try:
                iterator = provider.stream(actual_model, context)
                first = next(iterator, None)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if first is None:
                last_error = "模型流返回为空"
                continue
            if first.type == "error":
                last_error = first.error or last_error
                _close_stream(iterator)
                continue
            if first.type == "done" and not first.error:
                last_error = "模型返回空正文"
                _close_stream(iterator)
                continue
            yield (
                replace(first, failover=True) if (failed_before and first.type == "done") else first
            )
            try:
                for event in iterator:
                    if _expired(deadline):
                        yield StreamEvent(type="error", error=self._budget_error())
                        yield StreamEvent(type="done", error=self._budget_error())
                        return
                    yield (
                        replace(event, failover=True)
                        if (failed_before and event.type == "done")
                        else event
                    )
            finally:
                _close_stream(iterator)
            return
        yield StreamEvent(type="error", error=last_error)
        yield StreamEvent(type="done", error=last_error)


__all__ = ["FallbackProvider"]
