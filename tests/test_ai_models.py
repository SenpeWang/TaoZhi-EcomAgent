"""AI Models 注册表、事件流与 complete 聚合契约测试。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from taozhi.domain.ai.types import (
    AssistantMessage,
    Context,
    Model,
    StreamEvent,
    ToolCall,
    Usage,
)
from taozhi.infrastructure.ai.models import ModelNotFound, Models


@dataclass
class FakeProvider:
    """确定性 Provider 桩，按预置事件流返回。"""

    events: tuple[StreamEvent, ...]
    id: str = "fake"

    def models(self) -> tuple[Model, ...]:
        """返回单个 fake 模型。"""
        return (_MODEL,)

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """返回预置事件流。"""
        yield from self.events


_MODEL = Model(
    id="fake-1",
    name="Fake 1",
    provider="fake",
    api="fake",
    base_url="http://fake",
    context_window=8192,
    max_tokens=1024,
)


def _context() -> Context:
    """构造一个最小上下文。"""
    return Context(system_prompt="system", messages=(), tools=())


def test_register_and_get_model() -> None:
    """Provider 注册后可按 provider/model 查询。"""
    models = Models()
    models.register(FakeProvider(()))
    assert models.get_model("fake", "fake-1") == _MODEL
    assert models.list_models() == (_MODEL,)


def test_get_unknown_model_raises() -> None:
    """未知模型必须显式失败。"""
    models = Models()
    models.register(FakeProvider(()))
    with pytest.raises(ModelNotFound):
        models.get_model("fake", "missing")


def test_stream_emits_provider_events() -> None:
    """stream 原样转发 Provider 事件。"""
    events = (
        StreamEvent(type="start"),
        StreamEvent(type="text_delta", delta="你好"),
        StreamEvent(type="done", usage=Usage(input_tokens=10, output_tokens=2)),
    )
    models = Models()
    models.register(FakeProvider(events))
    assert tuple(models.stream(_MODEL, _context())) == events


def test_complete_aggregates_text_usage_and_stop_reason() -> None:
    """complete 聚合文本、usage 与正常 stop reason。"""
    usage = Usage(input_tokens=10, output_tokens=2, cache_read_tokens=4)
    models = Models()
    models.register(
        FakeProvider(
            (
                StreamEvent(type="start"),
                StreamEvent(type="text_delta", delta="你"),
                StreamEvent(type="text_delta", delta="好"),
                StreamEvent(type="done", usage=usage),
            )
        )
    )
    message = models.complete(_MODEL, _context())
    assert isinstance(message, AssistantMessage)
    assert message.content == "你好"
    assert message.stop_reason == "stop"
    assert message.usage == usage
    assert message.tool_calls == ()


def test_complete_collects_tool_calls() -> None:
    """tool_call 事件进入 AssistantMessage，供 Agent 执行。"""
    call = ToolCall(id="call-1", name="search", arguments={"query": "x"})
    models = Models()
    models.register(
        FakeProvider(
            (
                StreamEvent(type="tool_call", tool_call=call),
                StreamEvent(type="done"),
            )
        )
    )
    message = models.complete(_MODEL, _context())
    assert message.tool_calls == (call,)
    assert message.stop_reason == "tool_calls"


def test_error_event_sets_error_stop_reason() -> None:
    """Provider 错误必须进入 stop_reason=error，而非静默成功。"""
    models = Models()
    models.register(
        FakeProvider(
            (
                StreamEvent(type="error", error="upstream down"),
                StreamEvent(type="done", error="upstream down"),
            )
        )
    )
    message = models.complete(_MODEL, _context())
    assert message.stop_reason == "error"
    assert message.error == "upstream down"


def test_no_cached_tokens_is_none_not_zero() -> None:
    """Provider 未返回缓存字段时保持 None，不能伪造为 0。"""
    usage = Usage(input_tokens=1, output_tokens=1)
    assert usage.cache_read_tokens is None
