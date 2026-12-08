"""AI 层公共契约：Provider 与事件流。"""
from __future__ import annotations

from typing import Iterator, Protocol, runtime_checkable

from taozhi.domain.ai.types import Context, Model, StreamEvent


@runtime_checkable
class Provider(Protocol):
    """模型供应商适配器。"""

    id: str

    def models(self) -> tuple[Model, ...]:
        """返回该供应商的模型目录。"""
        ...

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """返回归一化流事件；请求错误必须编码进事件流。"""
        ...