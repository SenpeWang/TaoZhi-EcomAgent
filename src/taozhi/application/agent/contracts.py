"""Agent 公共契约：工具、事件、结果与终止原因。"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

from taozhi.domain.ai.types import (
    Context,
    Message,
    Model,
    StreamEvent,
    Tool,
    ToolCall,
    ToolResultMessage,
)

if TYPE_CHECKING:
    from .loop import Agent

StreamFn = Callable[[Model, Context], Iterator[StreamEvent]]
TurnContextBuilder = Callable[[int, tuple[Message, ...]], Context]
BeforeTurnHook = Callable[[int, "Agent"], "AgentStop | None"]
UnknownToolHandler = Callable[[ToolCall], str]
ToolExecutor = Callable[[Mapping[str, Any]], Any]


class AgentStop(str, Enum):
    """Agent 运行终止原因。"""

    STOP = "stop"
    """模型本轮无工具调用，自然收敛。"""

    TERMINAL = "terminal"
    """终止工具已执行，立即收敛。"""

    ERROR = "error"
    """回合返回错误，循环终止。"""

    MAX_TURNS = "max_turns"
    """轮次预算耗尽。"""

    HALTED = "halted"
    """轮前检查判定必须停止（预算/硬停止）。"""

    CANCELLED = "cancelled"
    """外部取消信号触发。"""

    TIMEOUT = "timeout"
    """时间预算耗尽。"""

    FINISHED = "finished"
    """业务动作已提前完成交付。"""

    LOOP_DETECTED = "loop_detected"
    """连续重复相同工具调用或连续多次工具失败触发死循环熔断。"""


@dataclass(frozen=True)
class AgentTool:
    """模型可调用工具：声明 + 执行 + 是否为终止/只读并行动作。"""

    spec: Tool
    execute: ToolExecutor
    terminal: bool = False
    read_only: bool = False


AgentEventType = Literal[
    "agent_start",
    "agent_end",
    "turn_start",
    "turn_end",
    "message_start",
    "message_end",
    "tool_execution_start",
    "tool_execution_end",
]


@dataclass(frozen=True)
class AgentEvent:
    """Agent 生命周期事件。"""

    type: AgentEventType
    message: Message | None = None
    tool_call: ToolCall | None = None
    result: ToolResultMessage | None = None
    error: str | None = None


@dataclass(frozen=True)
class AgentResult:
    """一次 prompt 的结果：最终正文、消息、事件、终止原因与轮次。"""

    content: str
    messages: tuple[Message, ...]
    events: tuple[AgentEvent, ...]
    stop: AgentStop = AgentStop.STOP
    turns: int = 0


__all__ = [
    "AgentEvent",
    "AgentEventType",
    "AgentResult",
    "AgentStop",
    "AgentTool",
    "BeforeTurnHook",
    "StreamFn",
    "ToolExecutor",
    "TurnContextBuilder",
    "UnknownToolHandler",
]
