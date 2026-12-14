"""AI 层公共类型：模型、上下文、消息、工具、事件与用量。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class ModelCost:
    """模型单价，单位为每百万 token。"""

    input: float = 0.0
    output: float = 0.0
    cache_read: float = 0.0
    cache_write: float = 0.0


@dataclass(frozen=True)
class Model:
    """一个可调用的模型。"""

    id: str
    name: str
    provider: str
    api: str
    base_url: str
    context_window: int
    max_tokens: int
    reasoning: bool = False
    cost: ModelCost = field(default_factory=ModelCost)


@dataclass(frozen=True)
class Tool:
    """模型可见的工具声明。"""

    name: str
    description: str
    parameters: Mapping[str, Any]
    output_schema: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ToolCall:
    """模型发起的工具调用。"""

    id: str
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class Usage:
    """一次模型调用的 token 与成本。"""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float = 0.0


@dataclass(frozen=True)
class SystemMessage:
    """系统消息。"""

    content: str


@dataclass(frozen=True)
class UserMessage:
    """用户消息。"""

    content: str


@dataclass(frozen=True)
class ToolResultMessage:
    """工具结果消息。"""

    tool_call_id: str
    tool_name: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class AssistantMessage:
    """助手消息与最终流结果。"""

    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    stop_reason: Literal["stop", "length", "tool_calls", "error", "aborted"] = "stop"
    usage: Usage | None = None
    error: str | None = None
    failover: bool = False


Message = SystemMessage | UserMessage | AssistantMessage | ToolResultMessage


@dataclass(frozen=True)
class Context:
    """一次 Provider 请求的上下文。"""

    system_prompt: str
    messages: tuple[Message, ...] = ()
    tools: tuple[Tool, ...] = ()
    max_tokens: int | None = None
    allow_overseas: bool | None = None
    response_format: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class StreamEvent:
    """Provider 归一化流事件。"""

    type: str
    delta: str = ""
    tool_call: ToolCall | None = None
    usage: Usage | None = None
    error: str | None = None
    failover: bool = False
