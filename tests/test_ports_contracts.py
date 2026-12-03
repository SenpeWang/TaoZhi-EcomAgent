"""应用端口契约：协议可由 fake 与真实适配器共同满足。"""
from __future__ import annotations

from taozhi.application.ports.common import Clock, IdGenerator, TraceSink
from taozhi.application.ports.documents import DocumentParser, ParsedDocument
from taozhi.application.ports.evaluation import DatasetRegistry
from taozhi.application.ports.model import ModelGateway
from taozhi.application.ports.search import SearchResult, WebSearchProvider


class _FakeClock:
    def now(self):
        from datetime import datetime, timezone
        return datetime(2026, 12, 3, tzinfo=timezone.utc)


class _FakeParser:
    def parse(self, data: bytes, mime_type: str) -> ParsedDocument:
        return ParsedDocument(body=data.decode("utf-8"), pages=[(0, data.decode("utf-8"))])


class _FakeSearch:
    def search(self, query: str, limit: int, timeout: float) -> list[SearchResult]:
        return [SearchResult(title=query, url="https://example.invalid", snippet="", source="fake")][:limit]


class _FakeModel:
    def chat(self, messages, *, tier="fast", system="", max_tokens=None):
        return "ok"

    def chat_json(self, messages, *, schema, tier="fast", system=""):
        return {}


def test_protocols_accept_structural_fakes():
    """端口是可运行时检查的 Protocol，fake 适配器无需继承。"""
    assert isinstance(_FakeClock(), Clock)
    assert isinstance(_FakeClock(), IdGenerator) is False
    assert isinstance(_FakeParser(), DocumentParser)
    assert isinstance(_FakeSearch(), WebSearchProvider)
    assert isinstance(_FakeModel(), ModelGateway)
    assert isinstance(_FakeSearch(), DatasetRegistry) is False


def test_search_result_is_typed_value():
    """搜索结果是冻结值对象，字段清晰。"""
    result = SearchResult(title="t", url="https://example.invalid", snippet="s", source="mcp")
    assert result.title == "t" and result.source == "mcp"