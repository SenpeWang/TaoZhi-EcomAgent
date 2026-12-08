"""Provider 通道回落：首选通道首事件失败时切换到下一通道。"""
from __future__ import annotations

from typing import Iterator

from taozhi.domain.ai.types import Context, Model, StreamEvent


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

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """依次尝试通道；全部失败时返回最后一个 error。"""
        last_error = "all providers failed"
        for provider, actual_model in self._entries:
            try:
                iterator = provider.stream(actual_model, context)  # type: ignore[attr-defined]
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