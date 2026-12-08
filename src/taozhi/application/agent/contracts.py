"""Agent 公共契约：回合、工具、事件、结果与终止原因。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Iterator, Literal, Mapping

from taozhi.domain.ai.types import (
    AssistantMessage,
    Context,
    Message,
    Model,
    StreamEvent,
    Tool,
    ToolCall,
    ToolResultMessage,
)

StreamFn = Callable[[Model, Context], Iterator[StreamEvent]]
TurnResponder = Callable[[int, Context], AssistantMessage]
TurnContextBuilder = Callable[[int, tuple[Message, ...]], Context]
BeforeTurnHook = Callable[[int], "AgentStop | None"]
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


def tool_call_turn(name: str, arguments: Mapping[str, Any], *, call_id: str = "") -> AssistantMessage:
    """构造只含一次工具调用的助手回合。

    Args:
        name: 工具名。
        arguments: 工具参数。
        call_id: 指定的调用 ID，省略时随机生成。

    Returns:
        带单个 ToolCall 的 AssistantMessage。
    """
    return AssistantMessage(
        content="",
        tool_calls=(
            ToolCall(
                id=call_id or f"call_{uuid.uuid4().hex[:12]}",
                name=name,
                arguments=dict(arguments),
            ),
        ),
        stop_reason="tool_calls",
    )


def text_turn(content: str) -> AssistantMessage:
    """构造纯文本助手回合，表示本轮不再调用工具。

    Args:
        content: 助手正文。

    Returns:
        stop_reason 为 stop 的 AssistantMessage。
    """
    return AssistantMessage(content=content, stop_reason="stop")


@dataclass(frozen=True)
class AgentTool:
    """模型可调用工具：声明 + 执行 + 是否为终止动作。"""

    spec: Tool
    execute: ToolExecutor
    terminal: bool = False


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
    """一次 prompt/continue 的结果。"""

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
    "TurnResponder",
    "UnknownToolHandler",
    "text_turn",
    "tool_call_turn",
]