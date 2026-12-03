"""通用应用端口：时钟、编号、诊断与审计。"""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class IdGenerator(Protocol):
    """提供全局唯一编号。"""

    def new(self, prefix: str) -> str:
        """生成带前缀的新编号。"""
        ...


@runtime_checkable
class TraceSink(Protocol):
    """接收运行期诊断事件。"""

    def event(self, code: str, status: str, error: BaseException | None = None) -> None:
        """记录一条诊断事件，不得向调用方抛出异常。"""
        ...
