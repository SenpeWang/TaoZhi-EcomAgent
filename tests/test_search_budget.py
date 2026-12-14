"""搜索总 deadline 回归：单一通道耗尽预算后不得继续串行挂起。"""

from __future__ import annotations

import time

from taozhi.infrastructure.tools import search_web as sw


def test_search_reserves_budget_for_fallback(monkeypatch):
    """单个 MCP 通道不得耗尽全部预算，必须为 DuckDuckGo 留出回退时间。"""
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def slow_mcp(*args, **kwargs):
        """模拟 MCP 慢调用，按分配预算推进时钟后返回空。"""
        clock[0] += float(kwargs.get("timeout") or 0.0)
        return []

    called = {"duck": False}
    monkeypatch.setattr(sw, "search_web_via_mcp", slow_mcp)
    monkeypatch.setattr(
        sw, "search_duckduckgo_html", lambda *a, **k: called.__setitem__("duck", True) or []
    )
    monkeypatch.setattr(sw, "search_bing_html", lambda *a, **k: [])
    items = sw.search_web("测试查询", timeout=5.0)
    assert items == []
    assert called["duck"] is True


def test_search_stops_after_total_deadline(monkeypatch):
    """MCP 通道耗尽量预算后，不再继续调用 DuckDuckGo/Bing。"""
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        sw, "search_web_via_mcp", lambda *args, **kwargs: clock.__setitem__(0, 10.0) or []
    )
    called = {"duck": False, "bing": False}
    monkeypatch.setattr(
        sw, "search_duckduckgo_html", lambda *a, **k: called.__setitem__("duck", True) or []
    )
    monkeypatch.setattr(
        sw, "search_bing_html", lambda *a, **k: called.__setitem__("bing", True) or []
    )
    items = sw.search_web("测试查询", timeout=5.0)
    assert items == []
    assert called == {"duck": False, "bing": False}


def test_search_still_tries_bing_after_duckduckgo_uses_reserved_window(monkeypatch):
    """DuckDuckGo 返回空且消耗主要预算后，仍必须尝试 Bing 兜底。"""
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sw, "search_web_via_mcp", lambda *args, **kwargs: [])

    def empty_duck(*args, **kwargs):
        """模拟 DuckDuckGo 反爬空页并推进时钟。"""
        clock[0] += float(kwargs.get("timeout") or 0.0)
        return []

    calls = {"bing": False}
    monkeypatch.setattr(sw, "search_duckduckgo_html", empty_duck)
    monkeypatch.setattr(
        sw,
        "search_bing_html",
        lambda *args, **kwargs: (
            calls.__setitem__("bing", True)
            or [
                {"title": "结果", "snippet": "摘要", "url": "https://example.com", "source": "bing"}
            ]
        ),
    )
    items = sw.search_web("测试查询", timeout=5.0)
    assert calls["bing"] is True
    assert items[0]["url"] == "https://example.com"
