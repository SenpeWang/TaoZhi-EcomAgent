"""通用应用端口：时钟、编号、诊断与审计。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """提供当前时间。"""

    def now(self) -> datetime:
        """返回当前时间。"""
        ...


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


@runtime_checkable
class AuditSink(Protocol):
    """接收业务审计事件。"""

    def record(self, actor_id: str, action: str, target_id: str, detail: dict[str, Any] | None = None) -> None:
        """记录审计事件。"""
        ...