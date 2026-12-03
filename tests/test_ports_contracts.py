"""应用端口契约：协议可由 fake 与真实适配器共同满足。"""
from __future__ import annotations

from taozhi.domain.interfaces.common import Clock, IdGenerator, TraceSink
from taozhi.domain.interfaces.documents import DocumentParser, ParsedDocument
from taozhi.domain.interfaces.evaluation import DatasetRegistry
from taozhi.domain.interfaces.model import ModelGateway


class _FakeClock:
    """_FakeClock 测试桩。"""
    def now(self):
        """now 测试桩。"""
        from datetime import datetime, timezone
        return datetime(2026, 12, 3, tzinfo=timezone.utc)


class _FakeParser:
    """_FakeParser 测试桩。"""
    def parse(self, data: bytes, mime_type: str) -> ParsedDocument:
        """parse 测试桩。"""
        return ParsedDocument(body=data.decode("utf-8"), pages=[(0, data.decode("utf-8"))])


class _FakeModel:
    """_FakeModel 测试桩。"""
    def chat(self, messages, *, tier="fast", system="", max_tokens=None):
        """chat 测试桩。"""
        return "ok"

    def chat_json(self, messages, *, schema, tier="fast", system=""):
        """chat_json 测试桩。"""
        return {}


def test_protocols_accept_structural_fakes():
    """端口是可运行时检查的 Protocol，fake 适配器无需继承。"""
    assert isinstance(_FakeClock(), Clock)
    assert isinstance(_FakeClock(), IdGenerator) is False
    assert isinstance(_FakeParser(), DocumentParser)
    assert isinstance(_FakeModel(), ModelGateway)
    assert isinstance(_FakeClock(), DatasetRegistry) is False