"""Pi 风格有状态 Agent：事件流、工具执行与 turn 循环。"""
from __future__ import annotations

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


@dataclass(frozen=True)
class AgentTool:
    """模型可调用工具：声明 + 执行。"""

    spec: Tool
    execute: Callable[[Mapping[str, Any]], str]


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


class Agent:
    """有状态 Agent：负责消息、事件、工具执行与 turn 循环。"""

    def __init__(
        self,
        *,
        model: Model,
        system_prompt: str,
        tools: tuple[AgentTool, ...],
        stream_fn: Callable[[Model, Context], Iterator[StreamEvent]],
        max_turns: int = 8,
    ) -> None:
        """初始化 Agent。"""
        if max_turns < 1:
            raise ValueError("max_turns 必须大于 0")
        self.model = model
        self.system_prompt = system_prompt
        self.tools = tools
        self._tool_map = {tool.spec.name: tool for tool in tools}
        self.stream_fn = stream_fn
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

    def _run(self) -> AgentResult:
        """执行直到无工具调用、预算耗尽或错误。"""
        self._events: list[AgentEvent] = []
        self._emit(AgentEvent("agent_start"))
        content = ""
        for _ in range(self.max_turns):
            self._emit(AgentEvent("turn_start"))
            context = Context(
                system_prompt=self.system_prompt,
                messages=tuple(self.messages),
                tools=tuple(tool.spec for tool in self.tools),
            )
            assistant = self._collect(context)
            self.messages.append(assistant)
            self._emit(AgentEvent("message_start", message=assistant))
            if assistant.error:
                self._emit(AgentEvent("message_end", message=assistant, error=assistant.error))
                self._emit(AgentEvent("turn_end", message=assistant))
                self._emit(AgentEvent("agent_end", message=assistant))
                return AgentResult(assistant.content, tuple(self.messages), tuple(self._events))
            self._emit(AgentEvent("message_end", message=assistant))
            content = assistant.content
            if not assistant.tool_calls:
                self._emit(AgentEvent("turn_end", message=assistant))
                break
            for call in assistant.tool_calls:
                self._emit(AgentEvent("tool_execution_start", tool_call=call))
                tool = self._tool_map.get(call.name)
                try:
                    value = tool.execute(call.arguments) if tool is not None else ""
                    result = ToolResultMessage(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        content=str(value),
                    )
                    error = None if tool is not None else f"unknown tool: {call.name}"
                except Exception as exc:
                    result = ToolResultMessage(
                        tool_call_id=call.id,
                        tool_name=call.name,
                        content="",
                        is_error=True,
                    )
                    error = f"{type(exc).__name__}: {exc}"
                self.messages.append(result)
                self._emit(AgentEvent("tool_execution_end", tool_call=call, result=result, error=error))
            self._emit(AgentEvent("turn_end", message=assistant))
        else:
            self._emit(AgentEvent("agent_end"))
            return AgentResult(content, tuple(self.messages), tuple(self._events))
        self._emit(AgentEvent("agent_end"))
        return AgentResult(content, tuple(self.messages), tuple(self._events))

    def _collect(self, context: Context) -> AssistantMessage:
        """消费 stream_fn 事件并聚合。"""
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