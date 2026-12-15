"""应用端口契约：协议可由 fake 与真实适配器共同满足。"""

from __future__ import annotations

from taozhi.domain.interfaces.agent_runtime import AgentRuntime
from taozhi.domain.interfaces.common import IdGenerator
from taozhi.domain.interfaces.documents import DocumentParser, ParsedDocument
from taozhi.domain.interfaces.model import ModelGateway
from taozhi.domain.interfaces.model_runtime import ModelEndpoint, ModelRuntime
from taozhi.infrastructure.agent.runtime import DefaultAgentRuntime
from taozhi.infrastructure.ai.runtime import AiModelRuntime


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
    assert isinstance(_FakeParser(), IdGenerator) is False
    assert isinstance(_FakeParser(), DocumentParser)
    assert isinstance(_FakeModel(), ModelGateway)


def test_agent_and_model_runtime_ports(monkeypatch):
    """DefaultAgentRuntime 与 AiModelRuntime 应满足领域端口并暴露 resolve_endpoint。"""
    from types import SimpleNamespace

    from taozhi import config as taozhi_config

    assert isinstance(DefaultAgentRuntime(), AgentRuntime)
    runtime = AiModelRuntime()
    assert isinstance(runtime, ModelRuntime)
    fake_settings = SimpleNamespace(
        bailian_base_url="https://bailian.invalid/v1",
        bailian_api_key="test-key",
        bailian_model="deepseek-v4.1-flash",
        llm_timeout=45.0,
    )
    monkeypatch.setattr(taozhi_config, "get_settings", lambda: fake_settings)
    endpoint = runtime.resolve_endpoint()
    assert endpoint == ModelEndpoint(
        provider_id="bailian",
        base_url="https://bailian.invalid/v1",
        api_key="test-key",
        model_id="deepseek-v4.1-flash",
        timeout=45.0,
    )
