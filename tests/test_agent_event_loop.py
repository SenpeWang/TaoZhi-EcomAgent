"""Pi 风格 Agent 事件循环契约测试（原生工具调用）。"""

from __future__ import annotations

from taozhi.domain.agent.contracts import AgentStop, AgentTool, ToolExecution
from taozhi.domain.ai.types import Model, StreamEvent, Tool, ToolCall
from taozhi.infrastructure.agent.harness import AgentHarness
from taozhi.infrastructure.agent.loop import Agent


def _model() -> Model:
    """构造测试模型。"""
    return Model(
        id="m",
        name="m",
        provider="fake",
        api="fake",
        base_url="",
        context_window=8192,
        max_tokens=1024,
    )


def _tool_event(name: str, arguments: dict, call_id: str) -> StreamEvent:
    """构造一个原生工具调用事件。"""
    return StreamEvent(
        type="tool_call", tool_call=ToolCall(id=call_id, name=name, arguments=arguments)
    )


def _text(text: str) -> StreamEvent:
    """构造一个文本增量事件。"""
    return StreamEvent(type="text_delta", delta=text)


def _scripted(turns: list[list[StreamEvent]]):
    """按轮次返回预置事件流的 stream_fn。"""
    queue = list(turns)

    def stream(model, context):
        """返回下一轮事件流。"""
        del model, context
        events = queue.pop(0) if queue else []
        yield from events
        yield StreamEvent(type="done")

    return stream


def _search_tool(calls: list) -> AgentTool:
    """构造记录调用参数的工具。"""
    return AgentTool(
        spec=Tool(name="search", description="search", parameters={"type": "object"}),
        execute=lambda args: calls.append(args) or "结果",
    )


def test_agent_emits_pi_like_lifecycle_events() -> None:
    """文本响应按 agent/turn/message 生命周期发事件。"""
    agent = Agent(model=_model(), stream_fn=_scripted([[_text("完成")]]), system_prompt="system")
    result = agent.prompt("hello")
    assert [event.type for event in result.events] == [
        "agent_start",
        "turn_start",
        "message_start",
        "message_end",
        "turn_end",
        "agent_end",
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
        del model
        seen["count"] += 1
        if seen["count"] == 1:
            yield _tool_event("search", {"q": "x"}, "c1")
            return
        assert any(getattr(message, "tool_call_id", "") == "c1" for message in context.messages)
        yield _text("工具完成")

    agent = Agent(
        model=_model(), stream_fn=stream, system_prompt="system", tools=(_search_tool(calls),)
    )
    result = agent.prompt("hello")
    assert calls == [{"q": "x"}]
    assert result.content == "工具完成"
    assert result.turns == 2
    types = [event.type for event in result.events]
    assert types.count("tool_execution_start") == 1
    assert types.count("tool_execution_end") == 1
    assert types.count("turn_start") == 2


def test_multi_tool_calls_in_one_turn_are_executed_in_order() -> None:
    """同一助手回合的多个原生 tool_calls 顺序执行后再进入下一轮。"""
    executed = []

    def first_tool(args):
        """记录首个工具调用。"""
        executed.append(("a", args))
        return "A"

    def second_tool(args):
        """记录第二个工具调用。"""
        executed.append(("b", args))
        return "B"

    tools = (
        AgentTool(spec=Tool(name="a", description="a", parameters={}), execute=first_tool),
        AgentTool(spec=Tool(name="b", description="b", parameters={}), execute=second_tool),
    )
    agent = Agent(
        model=_model(),
        stream_fn=_scripted(
            [
                [_tool_event("a", {"n": 1}, "c1"), _tool_event("b", {"n": 2}, "c2")],
                [_text("完成")],
            ]
        ),
        tools=tools,
    )
    result = agent.prompt("任务")
    assert executed == [("a", {"n": 1}), ("b", {"n": 2})]
    assert sum(event.type == "tool_execution_end" for event in result.events) == 2


def test_tool_error_is_recorded_as_tool_error_message() -> None:
    """工具异常不中断循环，toolResult 标记 is_error 并携带原因。"""
    tool = AgentTool(
        spec=Tool(name="bad", description="bad", parameters={}),
        execute=lambda args: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    agent = Agent(
        model=_model(),
        stream_fn=_scripted([[_tool_event("bad", {}, "c1")], [_text("降级")]]),
        tools=(tool,),
    )
    result = agent.prompt("hello")
    assert result.content == "降级"
    tool_results = [message for message in result.messages if getattr(message, "tool_call_id", "")]
    assert tool_results and tool_results[0].is_error
    assert "boom" in tool_results[0].content


def test_terminal_tool_ends_loop_without_extra_turn() -> None:
    """终止工具执行后立即结束循环，不再请求下一轮决策。"""
    executed = []
    calls = {"n": 0}

    def stream(model, context):
        """每轮都请求终止工具。"""
        del model, context
        calls["n"] += 1
        yield _tool_event("finalize", {}, f"c{calls['n']}")

    tool = AgentTool(
        spec=Tool(name="finalize", description="finalize", parameters={}),
        execute=lambda args: executed.append(args) or "已收敛",
        terminal=True,
    )
    agent = Agent(model=_model(), stream_fn=stream, tools=(tool,), max_turns=5)
    result = agent.prompt("任务")
    assert result.stop is AgentStop.TERMINAL
    assert executed == [{}]
    assert calls["n"] == 1


def test_before_turn_hook_can_stop_with_reason() -> None:
    """轮前钩子返回终止原因即结束，并记录到结果。"""
    calls = {"n": 0}

    def stream(model, context):
        """每轮请求一次工具。"""
        del model, context
        calls["n"] += 1
        yield _tool_event("search", {}, f"c{calls['n']}")

    def before_turn(turn, agent):
        """第二轮前触发硬停止。"""
        del agent
        return AgentStop.HALTED if turn == 2 else None

    agent = Agent(
        model=_model(),
        stream_fn=stream,
        tools=(_search_tool([]),),
        before_turn=before_turn,
        max_turns=5,
    )
    result = agent.prompt("任务")
    assert result.stop is AgentStop.HALTED
    assert calls["n"] == 1


def test_unknown_tool_uses_fallback_handler_and_continues() -> None:
    """未注册工具交由兜底处理，循环继续而非直接抛出。"""
    seen = []

    def stream(model, context):
        """首轮请求未注册工具，次轮收敛。"""
        del model, context
        yield _tool_event("missing", {}, "c1")

    def unknown(call):
        """记录未注册调用并返回拒绝文本。"""
        seen.append(call.name)
        return "未授权工具"

    agent = Agent(
        model=_model(),
        stream_fn=stream,
        on_unknown_tool=unknown,
        max_turns=1,
    )
    result = agent.prompt("任务")
    assert seen == ["missing"]
    tool_results = [message for message in result.messages if getattr(message, "tool_call_id", "")]
    assert tool_results and tool_results[0].is_error
    assert tool_results[0].content == "未授权工具"


def test_inject_appends_user_message_for_next_turn() -> None:
    """运行中注入的用户消息进入下一轮上下文。"""
    seen_contexts = []

    def stream(model, context):
        """记录上下文并在第二轮后收敛。"""
        del model
        seen_contexts.append(context)
        if len(seen_contexts) == 1:
            yield _tool_event("search", {}, "c1")
            return
        yield _text("完成")

    def before_turn(turn, agent):
        """第一轮后注入 Lead 指令。"""
        if turn == 2:
            agent.inject("[Lead 指令] 补充核查 1688 出厂价")
        return None

    agent = Agent(
        model=_model(),
        stream_fn=stream,
        tools=(_search_tool([]),),
        before_turn=before_turn,
        max_turns=3,
    )
    agent.prompt("任务")
    assert any(
        "补充核查 1688 出厂价" in str(message.content) for message in seen_contexts[1].messages
    )


def test_tool_ledger_records_executions_and_gaps() -> None:
    """Harness 工具账本按统一口径统计工具调用与缺口。"""
    ledger = AgentHarness().ledger
    ledger.record(
        ToolExecution(name="search_web", parameters={"query": "x"}, status="ok", data_count=2)
    )
    ledger.record(ToolExecution(name="get_current_time", parameters={}, status="ok"))
    ledger.record(
        ToolExecution(name="search_1688", parameters={}, status="error", dispatched=False)
    )
    ledger.note_gap("search_1688(error): 边界外工具")
    assert ledger.counts() == {"search_web": 1, "get_current_time": 1, "search_1688": 1}
    assert ledger.executions[2].failed
    assert ledger.gaps == ["search_1688(error): 边界外工具"]
