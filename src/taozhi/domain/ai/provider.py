"""AI 层公共契约：Provider、事件流与原生工具调用会话。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol, runtime_checkable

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


@runtime_checkable
class AgentModelSession(Protocol):
    """原生工具调用运行所需的模型会话：默认模型 + 归一化事件流。"""

    @property
    def model(self) -> Model:
        """返回本次运行使用的默认模型。"""
        ...

    def stream(self, context: Context) -> Iterator[StreamEvent]:
        """返回归一化事件流（含 tool_call 与 usage）。"""
        ...
