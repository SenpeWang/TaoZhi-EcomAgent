"""Pi 风格 Agent 事件循环契约测试。"""
from __future__ import annotations

from taozhi.application.agent.contracts import (
    AgentStop,
    AgentTool,
    text_turn,
    tool_call_turn,
)
from taozhi.application.agent.harness import AgentHarness, ToolExecution
from taozhi.application.agent.loop import Agent
from taozhi.domain.ai.types import Model, StreamEvent, Tool, ToolCall


def _model() -> Model:
    """构造测试模型。"""
    return Model(id="m", name="m", provider="fake", api="fake", base_url="", context_window=8192, max_tokens=1024)


def _stream_text(model, context):
    """返回一段文本事件流。"""
    return iter((StreamEvent(type="text_delta", delta="完成"), StreamEvent(type="done")))


def _search_tool(calls: list) -> AgentTool:
    """构造记录调用参数的工具。"""
    return AgentTool(
        spec=Tool(name="search", description="search", parameters={"type": "object"}),
        execute=lambda args: calls.append(args) or "结果",
    )


def test_agent_emits_pi_like_lifecycle_events() -> None:
    """文本响应按 agent/turn/message 生命周期发事件。"""
    agent = Agent(model=_model(), system_prompt="system", tools=(), stream_fn=_stream_text)
    result = agent.prompt("hello")
    assert [event.type for event in result.events] == [
        "agent_start", "turn_start", "message_start", "message_end", "turn_end", "agent_end",
    ]
    assert result.content == "完成"
    assert result.stop is AgentStop.STOP
    assert result.turns == 1


def test_agent_executes_tool_and_continues_loop() -> None:
    """tool call 执行后把 toolResult 写回上下文，再请求下一轮。"""
    calls = []
    seen = {"count": 0}

    def stream(model, context):
        """第一轮返回 tool call，第二轮返回工具结果后的文本。"""
        seen["count"] += 1
        if seen["count"] == 1:
            return iter((StreamEvent(type="tool_call", tool_call=ToolCall(id="c1", name="search", arguments={"q": "x"})), StreamEvent(type="done")))
        assert any(getattr(message, "tool_call_id", "") == "c1" for message in context.messages)
        return iter((StreamEvent(type="text_delta", delta="工具完成"), StreamEvent(type="done")))

    agent = Agent(model=_model(), system_prompt="system", tools=(_search_tool(calls),), stream_fn=stream)
    result = agent.prompt("hello")
    assert calls == [{"q": "x"}]
    assert result.content == "工具完成"
    assert result.turns == 2
    types = [event.type for event in result.events]
    assert types.count("tool_execution_start") == 1
    assert types.count("tool_execution_end") == 1
    assert types.count("turn_start") == 2


def test_tool_error_is_recorded_as_tool_error_message() -> None:
    """工具异常不中断循环，toolResult 标记 is_error。"""
    def stream(model, context):
        """工具执行前后返回不同事件流。"""
        if not any(getattr(message, "tool_call_id", "") for message in context.messages):
            return iter((StreamEvent(type="tool_call", tool_call=ToolCall(id="c1", name="bad", arguments={})), StreamEvent(type="done")))
        return iter((StreamEvent(type="text_delta", delta="降级"), StreamEvent(type="done")))

    tool = AgentTool(
        spec=Tool(name="bad", description="bad", parameters={"type": "object"}),
        execute=lambda args: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    agent = Agent(model=_model(), system_prompt="system", tools=(tool,), stream_fn=stream)
    result = agent.prompt("hello")
    assert result.content == "降级"
    tool_results = [message for message in result.messages if getattr(message, "tool_call_id", "")]
    assert tool_results and tool_results[0].is_error


def test_structured_responder_drives_tool_turns_without_stream() -> None:
    """业务策略可把结构化决策映射成工具回合，循环由 Agent 统一驱动。"""
    calls = []
    turns = {"n": 0}

    def responder(turn, context):
        """首轮调用工具，次轮收敛交卷。"""
        turns["n"] = turn
        if turn == 1:
            return tool_call_turn("search", {"q": "保温杯"})
        return text_turn("本轮结论")

    agent = Agent(tools=(_search_tool(calls),), responder=responder, max_turns=4)
    result = agent.prompt("任务")
    assert calls == [{"q": "保温杯"}]
    assert result.content == "本轮结论"
    assert result.stop is AgentStop.STOP
    assert turns["n"] == 2
    assert [event.type for event in result.events].count("turn_start") == 2


def test_terminal_tool_ends_loop_without_extra_turn() -> None:
    """终止工具执行后立即结束循环，不再请求下一轮决策。"""
    executed = []
    responder_calls = {"n": 0}

    def responder(turn, context):
        """每轮都请求终止工具。"""
        responder_calls["n"] += 1
        return tool_call_turn("finalize", {})

    tool = AgentTool(
        spec=Tool(name="finalize", description="finalize", parameters={"type": "object"}),
        execute=lambda args: executed.append(args) or "已收敛",
        terminal=True,
    )
    agent = Agent(tools=(tool,), responder=responder, max_turns=5)
    result = agent.prompt("任务")
    assert result.stop is AgentStop.TERMINAL
    assert executed == [{}]
    assert responder_calls["n"] == 1


def test_before_turn_hook_can_stop_with_reason() -> None:
    """轮前钩子返回终止原因即结束，并记录到结果。"""
    responder_calls = {"n": 0}

    def responder(turn, context):
        """记录决策次数并请求工具。"""
        responder_calls["n"] += 1
        return tool_call_turn("search", {})

    def before_turn(turn):
        """第二轮前触发硬停止。"""
        return AgentStop.HALTED if turn == 2 else None

    agent = Agent(
        tools=(_search_tool([]),),
        responder=responder,
        before_turn=before_turn,
        max_turns=5,
    )
    result = agent.prompt("任务")
    assert result.stop is AgentStop.HALTED
    assert responder_calls["n"] == 1


def test_unknown_tool_uses_fallback_handler_and_continues() -> None:
    """未注册工具交由兜底处理，循环继续而非直接抛出。"""
    seen = []

    def responder(turn, context):
        """首轮请求未注册工具，次轮收敛。"""
        if turn == 1:
            return tool_call_turn("missing", {})
        return text_turn("继续完成")

    def unknown(call):
        """记录未注册调用并返回拒绝文本。"""
        seen.append(call.name)
        return "未授权工具"

    agent = Agent(tools=(), responder=responder, on_unknown_tool=unknown, max_turns=3)
    result = agent.prompt("任务")
    assert seen == ["missing"]
    assert result.content == "继续完成"
    tool_results = [message for message in result.messages if getattr(message, "tool_call_id", "")]
    assert tool_results and tool_results[0].is_error
    assert tool_results[0].content == "未授权工具"


def test_tool_ledger_records_executions_and_gaps() -> None:
    """Harness 工具账本按统一口径统计工具调用与缺口。"""
    ledger = AgentHarness().ledger
    ledger.record(ToolExecution(name="search_web", parameters={"query": "x"}, status="ok", data_count=2))
    ledger.record(ToolExecution(name="get_current_time", parameters={}, status="ok"))
    ledger.record(ToolExecution(name="search_1688", parameters={}, status="error", dispatched=False))
    ledger.note_gap("search_1688(error): 边界外工具")
    assert ledger.counts() == {"search_web": 1, "get_current_time": 1, "search_1688": 1}
    assert ledger.executions[2].failed
    assert ledger.gaps == ["search_1688(error): 边界外工具"]