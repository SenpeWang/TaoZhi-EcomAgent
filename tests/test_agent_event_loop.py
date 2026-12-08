"""Pi 风格 Agent 事件循环契约测试。"""
from __future__ import annotations

from taozhi.application.agent.runtime import Agent, AgentTool
from taozhi.domain.ai.types import Model, StreamEvent, Tool, ToolCall


def _model() -> Model:
    """构造测试模型。"""
    return Model(id="m", name="m", provider="fake", api="fake", base_url="", context_window=8192, max_tokens=1024)


def _stream_text(model, context):
    """返回一段文本事件流。"""
    return iter((StreamEvent(type="text_delta", delta="完成"), StreamEvent(type="done")))


def test_agent_emits_pi_like_lifecycle_events() -> None:
    """文本响应按 agent/turn/message 生命周期发事件。"""
    agent = Agent(model=_model(), system_prompt="system", tools=(), stream_fn=_stream_text)
    result = agent.prompt("hello")
    assert [event.type for event in result.events] == [
        "agent_start", "turn_start", "message_start", "message_end", "turn_end", "agent_end",
    ]
    assert result.content == "完成"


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

    tool = AgentTool(
        spec=Tool(name="search", description="search", parameters={"type": "object"}),
        execute=lambda args: calls.append(args) or "结果",
    )
    agent = Agent(model=_model(), system_prompt="system", tools=(tool,), stream_fn=stream)
    result = agent.prompt("hello")
    assert calls == [{"q": "x"}]
    assert result.content == "工具完成"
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