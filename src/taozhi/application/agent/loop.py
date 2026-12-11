"""Agent turn 循环的唯一实现：事件、原生工具派发与终止语义。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import json

from taozhi.domain import telemetry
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
        """执行工具调用并返回结果消息、错误说明与是否终止，同时发送 TOOL 追踪 Span。"""
        args = dict(call.arguments or {})
        if "__malformed_json__" in args:
            detail = str(args.get("__parse_error__") or "JSON syntax error")
            message = f"工具参数 JSON 解析失败（{detail}），请输出严格合法的 JSON 对象后重试。"
            return ToolResultMessage(call.id, call.name, message, is_error=True), message, False
        tool = self._tool_map.get(call.name)
        if tool is None and self.on_unknown_tool is None:
            message = f"未注册工具：{call.name}"
            return ToolResultMessage(call.id, call.name, message, is_error=True), message, False
        if tool is None:
            with telemetry.node_span(f"tool.{call.name}", "TOOL", {"tool.name": call.name}):
                try:
                    content = self.on_unknown_tool(call)
                except Exception as exc:
                    return tool_error_result(call, exc), f"{type(exc).__name__}: {exc}", False
                return ToolResultMessage(call.id, call.name, str(content), is_error=True), f"unknown tool: {call.name}", False
        with telemetry.node_span(f"tool.{call.name}", "TOOL", {"tool.name": call.name}):
            try:
                value = tool.execute(call.arguments)
                return (
                    ToolResultMessage(call.id, call.name, str(value)),
                    None,
                    tool.terminal,
                )
            except Exception as exc:
                return tool_error_result(call, exc), f"{type(exc).__name__}: {exc}", False

    @staticmethod
    def _call_signature(call: ToolCall) -> str:
        """构造用于死循环检测的归一化工具调用指纹。"""
        return f"{call.name}:{json.dumps(dict(call.arguments or {}), sort_keys=True, ensure_ascii=False, default=lambda o: o.model_dump() if hasattr(o, 'model_dump') else str(o))}"

    def _run_parallel_batch(self, calls: tuple[ToolCall, ...]) -> list[tuple[ToolCall, ToolResultMessage, str | None, bool]]:
        """对同轮纯只读非终止工具调用并发执行，并严格按原请求顺序返回结果。"""
        with ThreadPoolExecutor(max_workers=min(8, len(calls))) as pool:
            futures = [pool.submit(copy_context().run, self._execute_tool, call) for call in calls]
            return [(call, *future.result()) for call, future in zip(calls, futures)]

    def _run(self) -> AgentResult:
        """执行直到无工具调用、终止工具、死循环熔断、预算耗尽或中止。"""
        self._events = []
        self._emit(AgentEvent("agent_start"))
        content = ""
        stop = AgentStop.MAX_TURNS
        turns = 0
        seen_calls: dict[str, int] = {}
        consecutive_errors = 0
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
            calls = assistant.tool_calls
            can_parallel = len(calls) > 1 and all(
                (tool := self._tool_map.get(call.name)) is not None
                and tool.read_only
                and not tool.terminal
                for call in calls
            )
            terminal = False
            loop_detected = False
            warn_repeat = False
            if can_parallel:
                for call in calls:
                    self._emit(AgentEvent("tool_execution_start", tool_call=call))
                batch = self._run_parallel_batch(calls)
            else:
                batch = []
                for call in calls:
                    self._emit(AgentEvent("tool_execution_start", tool_call=call))
                    result, error, is_terminal = self._execute_tool(call)
                    batch.append((call, result, error, is_terminal))
                    if is_terminal and not result.is_error:
                        break
            for call, result, error, is_terminal in batch:
                self.messages.append(result)
                self._emit(AgentEvent("tool_execution_end", tool_call=call, result=result, error=error))
                terminal = terminal or is_terminal
                consecutive_errors = consecutive_errors + 1 if result.is_error else 0
                if not is_terminal:
                    sig = self._call_signature(call)
                    count = seen_calls.get(sig, 0) + 1
                    seen_calls[sig] = count
                    if count == 2:
                        warn_repeat = True
                    elif count >= 3:
                        loop_detected = True
                if consecutive_errors >= 4:
                    loop_detected = True
            if warn_repeat and not loop_detected and not terminal:
                self.messages.append(
                    UserMessage(content="[系统纠偏] 检测到连续重复相同的工具调用，请更换查询词/参数或基于现有证据总结交卷。")
                )
            self._emit(AgentEvent("turn_end", message=assistant))
            if terminal:
                stop = AgentStop.TERMINAL
                break
            if loop_detected:
                stop = AgentStop.LOOP_DETECTED
                break
        self._emit(AgentEvent("agent_end"))
        return AgentResult(content, tuple(self.messages), tuple(self._events), stop, turns)


def tool_error_result(call: ToolCall, exc: Exception) -> ToolResultMessage:
    """把工具异常转换为携带原因的错误工具结果。"""
    return ToolResultMessage(
        call.id, call.name, f"工具执行失败：{type(exc).__name__}: {exc}", is_error=True
    )


__all__ = ["Agent", "tool_error_result"]