"""Agent 公共领域契约：工具声明、事件流、执行记录、工作区模式与终止原因。"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal

from taozhi.domain.ai.types import (
    Context,
    Message,
    Model,
    StreamEvent,
    Tool,
    ToolCall,
    ToolResultMessage,
)
from taozhi.domain.tool_result import ToolOutcome

StreamFn = Callable[[Model, Context], Iterator[StreamEvent]]
TurnContextBuilder = Callable[[int, tuple[Message, ...]], Context]
BeforeTurnHook = Callable[[int, Any], "AgentStop | None"]
UnknownToolHandler = Callable[[ToolCall], str]
ToolExecutor = Callable[[Mapping[str, Any]], Any]


class WorkspaceMode(str, Enum):
    """智能体沙箱隔离模式，控制工作目录的共享与派生隔离。"""

    INHERIT = "inherit"
    SHARE = "share"
    BRANCH = "branch"


class ArtifactMetadata:
    """定义工件元数据属性契约。"""

    def __init__(
        self,
        summary: str,
        user_facing: bool = True,
        request_feedback: bool = False,
    ) -> None:
        """初始化工件元数据。

        Args:
            summary: 详细多行摘要说明。
            user_facing: 是否向终端用户直接展示。
            request_feedback: 是否请求用户确认/反馈。
        """
        self.summary = summary
        self.user_facing = user_facing
        self.request_feedback = request_feedback

    def to_dict(self) -> dict[str, Any]:
        """序列化为字典。

        Returns:
            元数据字典。
        """
        return {
            "Summary": self.summary,
            "UserFacing": self.user_facing,
            "RequestFeedback": self.request_feedback,
        }


class AgentStop(str, Enum):
    """Agent 运行终止原因。"""

    STOP = "stop"
    TERMINAL = "terminal"
    ERROR = "error"
    MAX_TURNS = "max_turns"
    HALTED = "halted"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    FINISHED = "finished"
    LOOP_DETECTED = "loop_detected"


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
    stop: AgentStop
    turns: int


def summarize_outcome(outcome: ToolOutcome) -> str:
    """生成工具回执的单行摘要。

    Args:
        outcome: 工具回执。

    Returns:
        供进度信标与审计记录复用的单行摘要。
    """
    if outcome.status == "unknown":
        return f"状态=unknown: {outcome.error_reason or '写操作超时，服务端状态未知（可能已生效）'}"
    if outcome.status != "ok":
        return f"状态={outcome.status}: {outcome.error_reason or '无匹配数据'}"
    return f"提取 {outcome.data_count} 条结果 (耗时 {outcome.elapsed}s)"


@dataclass(frozen=True)
class ToolExecution:
    """一次工具执行的客观结果。"""

    name: str
    parameters: Mapping[str, Any]
    status: str
    summary: str = ""
    data_count: int = 0
    dispatched: bool = True
    elapsed: float = 0.0

    @property
    def failed(self) -> bool:
        """是否属于失败或结果未知类状态。"""
        return self.status in ("error", "timeout", "unknown", "cancelled")

    @property
    def succeeded(self) -> bool:
        """是否成功返回。"""
        return self.status == "ok"


__all__ = [
    "AgentEvent",
    "AgentEventType",
    "AgentResult",
    "AgentStop",
    "AgentTool",
    "ArtifactMetadata",
    "BeforeTurnHook",
    "StreamFn",
    "ToolExecution",
    "ToolExecutor",
    "TurnContextBuilder",
    "UnknownToolHandler",
    "WorkspaceMode",
    "summarize_outcome",
]
