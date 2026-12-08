"""Pi 风格有状态 Agent：事件流、工具执行与 turn 循环的唯一实现。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping

from taozhi.domain.ai.types import (
    AssistantMessage,
    Context,
    Message,
    Model,
    StreamEvent,
    Tool,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)

TurnResponder = Callable[[int, Context], AssistantMessage]
TurnContextBuilder = Callable[[int, tuple[Message, ...]], Context]
BeforeTurnHook = Callable[[int], str | None]
UnknownToolHandler = Callable[[ToolCall], str]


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
    execute: Callable[[Mapping[str, Any]], Any]
    terminal: bool = False


@dataclass(frozen=True)
class AgentEvent:
    """Agent 生命周期事件。"""

    type: str
    message: Any = None
    tool_call: ToolCall | None = None
    result: Any = None
    error: str | None = None


@dataclass(frozen=True)
class AgentResult:
    """一次 prompt/continue 的结果。"""

    content: str
    messages: tuple[Message, ...]
    events: tuple[AgentEvent, ...]
    stop_reason: str = "stop"


class Agent:
    """有状态 Agent：负责消息、事件、工具执行与 turn 循环。

    两种回合来源共用同一循环：

    - 原生流式工具调用：传入 ``model`` 与 ``stream_fn``；
    - 业务结构化策略：传入 ``responder``，由策略把结构化决策映射成工具调用回合
      或文本回合。
    """

    def __init__(
        self,
        *,
        model: Model | None = None,
        system_prompt: str = "",
        tools: tuple[AgentTool, ...] = (),
        stream_fn: Callable[[Model, Context], Iterator[StreamEvent]] | None = None,
        responder: TurnResponder | None = None,
        turn_context: TurnContextBuilder | None = None,
        before_turn: BeforeTurnHook | None = None,
        on_unknown_tool: UnknownToolHandler | None = None,
        max_turns: int = 8,
    ) -> None:
        """初始化 Agent。

        Args:
            model: 原生流式模式的默认模型。
            system_prompt: 原生流式模式默认 system 提示词。
            tools: 注册工具。
            stream_fn: 原生流式模式的模型事件流函数。
            responder: 策略式回合生产者，优先于 stream_fn。
            turn_context: 每轮上下文构建器，默认使用静态 system 与历史消息。
            before_turn: 每轮开始前的检查钩子，返回非空原因即终止。
            on_unknown_tool: 未注册工具的兜底处理，返回工具结果文本。
            max_turns: turn 预算。
        """
        if max_turns < 1:
            raise ValueError("max_turns 必须大于 0")
        if responder is None and (model is None or stream_fn is None):
            raise ValueError("Agent 需要 responder 或 (model, stream_fn)")
        self.model = model
        self.system_prompt = system_prompt
        self.tools = tools
        self._tool_map = {tool.spec.name: tool for tool in tools}
        self.stream_fn = stream_fn
        self.responder = responder or self._stream_responder
        self.turn_context = turn_context or self._default_context
        self.before_turn = before_turn
        self.on_unknown_tool = on_unknown_tool
        self.max_turns = max_turns
        self.messages: list[Message] = []
        self._listeners: list[Callable[[AgentEvent], None]] = []

    def subscribe(self, listener: Callable[[AgentEvent], None]) -> None:
        """注册事件监听器。"""
        self._listeners.append(listener)

    def prompt(self, text: str) -> AgentResult:
        """追加用户消息并运行 turn 循环。"""
        self.messages.append(UserMessage(content=text))
        return self._run()

    def _emit(self, event: AgentEvent) -> None:
        """追加事件并通知订阅者。"""
        self._events.append(event)
        for listener in self._listeners:
            listener(event)

    def _default_context(self, turn: int, messages: tuple[Message, ...]) -> Context:
        """用静态 system 与累计消息构造默认上下文。"""
        del turn
        return Context(
            system_prompt=self.system_prompt,
            messages=messages,
            tools=tuple(tool.spec for tool in self.tools),
        )

    def _stream_responder(self, turn: int, context: Context) -> AssistantMessage:
        """消费模型事件流并聚合为助手回合。"""
        del turn
        if self.model is None or self.stream_fn is None:
            return AssistantMessage(stop_reason="error", error="Agent 缺少 model/stream_fn")
        parts: list[str] = []
        tool_calls: list[ToolCall] = []
        error: str | None = None
        try:
            for event in self.stream_fn(self.model, context):
                if event.type == "text_delta":
                    parts.append(event.delta)
                elif event.type == "tool_call" and event.tool_call is not None:
                    tool_calls.append(event.tool_call)
                elif event.type == "error":
                    error = event.error or "provider error"
        except Exception as exc:
            return AssistantMessage(stop_reason="error", error=f"{type(exc).__name__}: {exc}")
        return AssistantMessage(
            content="".join(parts),
            tool_calls=tuple(tool_calls),
            stop_reason="tool_calls" if tool_calls else ("error" if error else "stop"),
            error=error,
        )

    def _execute_tool(self, call: ToolCall) -> tuple[ToolResultMessage, str | None, bool]:
        """执行工具调用并返回结果消息、错误说明与是否终止。"""
        tool = self._tool_map.get(call.name)
        if tool is None and self.on_unknown_tool is not None:
            try:
                content = self.on_unknown_tool(call)
            except Exception as exc:
                return ToolResultMessage(call.id, call.name, "", is_error=True), f"{type(exc).__name__}: {exc}", False
            return ToolResultMessage(call.id, call.name, str(content), is_error=True), f"unknown tool: {call.name}", False
        try:
            value = tool.execute(call.arguments) if tool is not None else ""
            return (
                ToolResultMessage(call.id, call.name, str(value)),
                None if tool is not None else f"unknown tool: {call.name}",
                bool(tool is not None and tool.terminal),
            )
        except Exception as exc:
            return ToolResultMessage(call.id, call.name, "", is_error=True), f"{type(exc).__name__}: {exc}", False

    def _run(self) -> AgentResult:
        """执行直到无工具调用、终止工具、预算耗尽或中止。"""
        self._events: list[AgentEvent] = []
        self._emit(AgentEvent("agent_start"))
        content = ""
        stop_reason = "max_turns"
        for turn in range(1, self.max_turns + 1):
            self._emit(AgentEvent("turn_start"))
            reason = self.before_turn(turn) if self.before_turn is not None else None
            if reason is not None:
                stop_reason = reason
                break
            context = self.turn_context(turn, tuple(self.messages))
            assistant = self.responder(turn, context)
            self.messages.append(assistant)
            self._emit(AgentEvent("message_start", message=assistant))
            if assistant.error:
                self._emit(AgentEvent("message_end", message=assistant, error=assistant.error))
                self._emit(AgentEvent("turn_end", message=assistant))
                stop_reason = "error"
                break
            self._emit(AgentEvent("message_end", message=assistant))
            content = assistant.content
            if not assistant.tool_calls:
                self._emit(AgentEvent("turn_end", message=assistant))
                stop_reason = "stop"
                break
            terminal = False
            for call in assistant.tool_calls:
                self._emit(AgentEvent("tool_execution_start", tool_call=call))
                result, error, is_terminal = self._execute_tool(call)
                self.messages.append(result)
                self._emit(AgentEvent("tool_execution_end", tool_call=call, result=result, error=error))
                terminal = terminal or is_terminal
            self._emit(AgentEvent("turn_end", message=assistant))
            if terminal:
                stop_reason = "terminal"
                break
        self._emit(AgentEvent("agent_end"))
        return AgentResult(content, tuple(self.messages), tuple(self._events), stop_reason)