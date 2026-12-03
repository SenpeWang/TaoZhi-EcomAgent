"""搜索总 deadline 回归：单一通道耗尽预算后不得继续串行挂起。"""
from __future__ import annotations

from taozhi.core.tools import search_web as sw


def test_search_stops_after_total_deadline(monkeypatch):
    """MCP 通道耗尽量预算后，不再继续调用 DuckDuckGo/Bing。"""
    clock = [0.0]
    monkeypatch.setattr(sw.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sw, "search_web_via_mcp", lambda *args, **kwargs: clock.__setitem__(0, 10.0) or [])
    called = {"duck": False, "bing": False}
    monkeypatch.setattr(sw, "search_duckduckgo_html", lambda *a, **k: called.__setitem__("duck", True) or [])
    monkeypatch.setattr(sw, "search_bing_html", lambda *a, **k: called.__setitem__("bing", True) or [])
    items = sw.search_web("测试查询", timeout=5.0)
    assert items == []
    assert called == {"duck": False, "bing": False}