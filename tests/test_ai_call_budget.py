"""AI 层单次调用墙钟预算：超时以 error/done 结束并关闭底层流。"""

from __future__ import annotations

import time
from types import SimpleNamespace

import openai

from taozhi.domain.ai.types import Context, Model, StreamEvent, UserMessage
from taozhi.infrastructure.ai.fallback import FallbackProvider
from taozhi.infrastructure.ai.openai_compatible import OpenAICompatibleProvider, ProviderConfig


def _model() -> Model:
    """构造测试模型。

    Returns:
        测试模型。
    """
    return Model(
        id="m1",
        name="M1",
        provider="fake",
        api="openai-completions",
        base_url="http://fake",
        context_window=8192,
        max_tokens=1024,
    )


def _context() -> Context:
    """构造测试上下文。

    Returns:
        含单条用户消息的上下文。
    """
    return Context(system_prompt="sys", messages=(UserMessage(content="hi"),))


class _SlowProvider:
    """首段文本后长时间停顿的假通道，用于验证墙钟预算。"""

    def __init__(self, delay: float) -> None:
        """保存停顿秒数并初始化关闭标记。

        Args:
            delay: 首段文本后停顿的秒数。
        """
        self.delay = delay
        self.closed = False

    def models(self):
        """返回空模型目录。"""
        return ()

    def stream(self, model, context):
        """产出文本与结束事件，并在首段文本后停顿。

        Args:
            model: 被忽略的模型。
            context: 被忽略的上下文。
        """
        try:
            yield StreamEvent(type="text_delta", delta="a")
            time.sleep(self.delay)
            yield StreamEvent(type="text_delta", delta="b")
            yield StreamEvent(type="done")
        finally:
            self.closed = True


def _fallback(provider: _SlowProvider, budget: float) -> FallbackProvider:
    """构造只含单个假通道的回退链。

    Args:
        provider: 假通道。
        budget: 单次调用墙钟预算秒数。

    Returns:
        回退链。
    """
    return FallbackProvider(
        id="fake", model=_model(), entries=((provider, _model()),), budget_seconds=budget
    )


def test_stream_stops_at_call_budget_and_closes_provider_stream():
    """超出预算的流式调用必须以 error/done 收尾、停止消费并关闭底层迭代器。"""
    provider = _SlowProvider(delay=0.6)
    fallback = _fallback(provider, budget=0.2)
    started = time.monotonic()
    events = list(fallback.stream(_model(), _context()))
    elapsed = time.monotonic() - started
    assert [event.type for event in events] == ["text_delta", "error", "done"]
    assert events[0].delta == "a"
    assert "预算" in (events[1].error or "")
    assert [event.delta for event in events if event.type == "text_delta"] == ["a"]
    assert provider.closed
    assert elapsed < 3.0


def test_complete_reports_budget_error():
    """非流式完成同样受预算约束并返回 error 终态。"""
    provider = _SlowProvider(delay=0.6)
    fallback = _fallback(provider, budget=0.2)
    result = fallback.complete(_model(), _context())
    assert result.stop_reason == "error"
    assert "预算" in (result.error or "")


def test_stream_within_budget_keeps_normal_semantics():
    """预算内调用不受影响，事件与结束状态保持原样。"""
    provider = _SlowProvider(delay=0.0)
    fallback = _fallback(provider, budget=5.0)
    events = list(fallback.stream(_model(), _context()))
    assert [event.type for event in events] == ["text_delta", "text_delta", "done"]
    assert [event.delta for event in events if event.type == "text_delta"] == ["a", "b"]
    assert provider.closed


def test_default_client_timeout_is_capped_by_budget(monkeypatch):
    """默认 OpenAI 客户端的网络超时取通道超时与调用预算的较小值，且不做 SDK 重试。"""
    captured: dict = {}

    def fake_openai(**kwargs):
        """记录客户端构造参数并返回空客户端桩。"""
        captured.update(kwargs)
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace()))

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    provider = OpenAICompatibleProvider(
        ProviderConfig(
            id="fake",
            name="Fake",
            base_url="http://fake",
            api_key="k",
            models=(_model(),),
            timeout=120.0,
            budget_seconds=7.0,
        )
    )
    provider._default_client()
    assert captured["timeout"] == 7.0
    assert captured["max_retries"] == 0


def test_default_client_keeps_channel_timeout_when_budget_is_larger(monkeypatch):
    """预算大于通道超时时保留通道自身的网络超时。"""
    captured: dict = {}

    def fake_openai(**kwargs):
        """记录客户端构造参数并返回空客户端桩。"""
        captured.update(kwargs)
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace()))

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    provider = OpenAICompatibleProvider(
        ProviderConfig(
            id="fake",
            name="Fake",
            base_url="http://fake",
            api_key="k",
            models=(_model(),),
            timeout=30.0,
            budget_seconds=300.0,
        )
    )
    provider._default_client()
    assert captured["timeout"] == 30.0
