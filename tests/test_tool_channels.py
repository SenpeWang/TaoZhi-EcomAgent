"""通道降级执行器的预算、重试、熔断、融合与诊断回归。"""

from __future__ import annotations

from types import SimpleNamespace

from taozhi.infrastructure.tools import channels
from taozhi.infrastructure.tools.channels import ChannelResult, ChannelSpec, degrade


def _settings(**overrides):
    """构造通道策略设置，避免依赖真实环境。"""
    base = {
        "tool_channel_max_retries": 1,
        "tool_channel_cooldown_seconds": 30,
        "tool_channel_failure_threshold": 2,
        "tool_channel_backoff_seconds": 0.0,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_transient_failure_retries_then_succeeds(monkeypatch):
    """瞬时失败按策略重试，成功后退避重试不重复。"""
    monkeypatch.setattr(channels, "get_settings", lambda: _settings())
    calls = {"count": 0}

    def flaky(_timeout):
        """首次超时，重试成功。"""
        calls["count"] += 1
        if calls["count"] == 1:
            return ChannelResult("flaky", "timeout")
        return ChannelResult("flaky", "ok", items=[{"title": "x", "url": "https://example.com/x"}])

    result = degrade("t", [ChannelSpec("flaky", flaky)], limit=5, budget_seconds=5)
    assert result.status == "ok"
    assert calls["count"] == 2
    assert len(result.items) == 1


def test_permanent_failure_is_not_retried(monkeypatch):
    """被拦截等永久失败不应重试。"""
    monkeypatch.setattr(channels, "get_settings", lambda: _settings())
    calls = {"count": 0}

    def blocked(_timeout):
        """返回永久拦截状态。"""
        calls["count"] += 1
        return ChannelResult("blocked", "blocked", error_code="tool.channel_blocked")

    result = degrade("t", [ChannelSpec("blocked", blocked)], limit=5, budget_seconds=5)
    assert result.status == "error"
    assert result.error_code == "tool.channel_blocked"
    assert calls["count"] == 1


def test_circuit_opens_and_skips_after_threshold(monkeypatch):
    """连续失败达到阈值后，后续调用跳过该通道。"""
    monkeypatch.setattr(channels, "get_settings", lambda: _settings(tool_channel_max_retries=0))
    calls = {"count": 0}

    def broken(_timeout):
        """持续返回不可用。"""
        calls["count"] += 1
        return ChannelResult("broken", "unavailable")

    spec = ChannelSpec("broken", broken)
    degrade("t", [spec], limit=5, budget_seconds=5)
    degrade("t", [spec], limit=5, budget_seconds=5)
    result = degrade("t", [spec], limit=5, budget_seconds=5)
    assert result.status == "error"
    assert result.error_code == "tool.channel_open"
    assert calls["count"] == 2


def test_budget_is_capped_per_channel(monkeypatch):
    """单通道超时不得超过剩余全局预算。"""
    monkeypatch.setattr(channels, "get_settings", lambda: _settings(tool_channel_max_retries=0))
    seen = {}

    def slow(timeout):
        """记录传入超时并返回空结果。"""
        seen["timeout"] = timeout
        return ChannelResult("slow", "empty")

    degrade("t", [ChannelSpec("slow", slow, timeout=30)], limit=5, budget_seconds=2)
    assert 0 < seen["timeout"] <= 2


def test_results_are_fused_and_deduplicated(monkeypatch):
    """多通道条目按 URL 去重合并，保留首次出现顺序。"""
    monkeypatch.setattr(channels, "get_settings", lambda: _settings())

    def first(_timeout):
        """返回首条结果。"""
        return ChannelResult("first", "ok", items=[{"title": "A", "url": "https://example.com/a"}])

    def second(_timeout):
        """返回重复与新增结果。"""
        return ChannelResult(
            "second",
            "ok",
            items=[
                {"title": "A2", "url": "https://example.com/a"},
                {"title": "B", "url": "https://example.com/b"},
            ],
        )

    result = degrade(
        "t", [ChannelSpec("first", first), ChannelSpec("second", second)], limit=5, budget_seconds=5
    )
    assert [item["title"] for item in result.items] == ["A", "B"]
    assert result.partial is False


def test_all_empty_returns_empty_not_error(monkeypatch):
    """所有通道合法无结果时返回 empty，而不是 error。"""
    monkeypatch.setattr(channels, "get_settings", lambda: _settings())

    def empty(_timeout):
        """返回合法空结果。"""
        return ChannelResult("empty", "empty")

    result = degrade("t", [ChannelSpec("empty", empty)], limit=5, budget_seconds=5)
    assert result.status == "empty"
    assert result.error_code == ""
