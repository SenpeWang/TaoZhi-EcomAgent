"""Agent turn 循环的唯一实现：事件、原生工具派发与终止语义。"""
from __future__ import annotations

from taozhi.domain.ai.types import (
    AssistantMessage,
    Context,
    Message,
    Model,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)

from .contracts import (
    AgentEvent,
    AgentResult,
    AgentStop,
    AgentTool,
    BeforeTurnHook,
    StreamFn,
    TurnContextBuilder,
    UnknownToolHandler,
)


class Agent:
    """有状态 Agent：负责消息、事件、原生工具执行与 turn 循环。"""

    def __init__(
        self,
        *,
        model: Model,
        stream_fn: StreamFn,
        system_prompt: str = "",
        tools: tuple[AgentTool, ...] = (),
        turn_context: TurnContextBuilder | None = None,
        before_turn: BeforeTurnHook | None = None,
        on_unknown_tool: UnknownToolHandler | None = None,
        max_turns: int = 8,
    ) -> None:
        """初始化 Agent。

        Args:
            model: 本次运行使用的模型。
            stream_fn: 原生工具调用事件流函数。
            system_prompt: 默认 system 提示词。
            tools: 注册工具。
            turn_context: 每轮上下文构建器，默认使用静态 system 与历史消息。
            before_turn: 每轮开始前的检查钩子，返回终止原因即结束。
            on_unknown_tool: 未注册工具的兜底处理，返回工具结果文本。
            max_turns: turn 预算。
        """
        if max_turns < 1:
            raise ValueError("max_turns 必须大于 0")
        self.model = model
        self.stream_fn = stream_fn
        self.system_prompt = system_prompt
        self.tools = tools
        self._tool_map = {tool.spec.name: tool for tool in tools}
        self.turn_context = turn_context or self._default_context
        self.before_turn = before_turn
        self.on_unknown_tool = on_unknown_tool
        self.max_turns = max_turns
        self.messages: list[Message] = []
        self._events: list[AgentEvent] = []

    def prompt(self, text: str) -> AgentResult:
        """追加用户消息并运行 turn 循环。"""
        self.messages.append(UserMessage(content=text))
        return self._run()

    def inject(self, text: str) -> None:
        """运行中注入一条用户消息（Lead 干预等），下一轮上下文可见。"""
        self.messages.append(UserMessage(content=text))

    def _emit(self, event: AgentEvent) -> None:
        """追加生命周期事件。"""
        self._events.append(event)

    def _default_context(self, turn: int, messages: tuple[Message, ...]) -> Context:
        """用静态 system 与累计消息构造默认上下文。"""
        del turn
        return Context(
            system_prompt=self.system_prompt,
            messages=messages,
            tools=tuple(tool.spec for tool in self.tools),
        )

    def _collect(self, context: Context) -> AssistantMessage:
        """消费原生流事件并聚合为助手回合。"""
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
        if tool is None and self.on_unknown_tool is None:
            message = f"未注册工具：{call.name}"
            return ToolResultMessage(call.id, call.name, message, is_error=True), message, False
        if tool is None:
            try:
                content = self.on_unknown_tool(call)
            except Exception as exc:
                return tool_error_result(call, exc), f"{type(exc).__name__}: {exc}", False
            return ToolResultMessage(call.id, call.name, str(content), is_error=True), f"unknown tool: {call.name}", False
        try:
            value = tool.execute(call.arguments)
            return (
                ToolResultMessage(call.id, call.name, str(value)),
                None,
                tool.terminal,
            )
        except Exception as exc:
            return tool_error_result(call, exc), f"{type(exc).__name__}: {exc}", False

    def _run(self) -> AgentResult:
        """执行直到无工具调用、终止工具、预算耗尽或中止。"""
        self._events = []
        self._emit(AgentEvent("agent_start"))
        content = ""
        stop = AgentStop.MAX_TURNS
        turns = 0
        for turn in range(1, self.max_turns + 1):
            turns = turn
            self._emit(AgentEvent("turn_start"))
            reason = self.before_turn(turn, self) if self.before_turn is not None else None
            if reason is not None:
                stop = reason
                break
            context = self.turn_context(turn, tuple(self.messages))
            assistant = self._collect(context)
            self.messages.append(assistant)
            self._emit(AgentEvent("message_start", message=assistant))
            if assistant.error:
                self._emit(AgentEvent("message_end", message=assistant, error=assistant.error))
                self._emit(AgentEvent("turn_end", message=assistant))
                stop = AgentStop.ERROR
                break
            self._emit(AgentEvent("message_end", message=assistant))
            content = assistant.content
            if not assistant.tool_calls:
                self._emit(AgentEvent("turn_end", message=assistant))
                stop = AgentStop.STOP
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
                stop = AgentStop.TERMINAL
                break
        self._emit(AgentEvent("agent_end"))
        return AgentResult(content, tuple(self.messages), tuple(self._events), stop, turns)


def tool_error_result(call: ToolCall, exc: Exception) -> ToolResultMessage:
    """把工具异常转换为携带原因的错误工具结果。"""
    return ToolResultMessage(
        call.id, call.name, f"工具执行失败：{type(exc).__name__}: {exc}", is_error=True
    )


__all__ = ["Agent", "tool_error_result"]