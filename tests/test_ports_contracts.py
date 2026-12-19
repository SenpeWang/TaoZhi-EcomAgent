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


def test_rag_pluggable_strategy_protocols():
    """RAG 压缩、核验、引用重排与精排默认策略及无继承替身桩均满足领域端口协议。"""
    from taozhi.domain.interfaces.rag import (
        AnswerVerifier,
        CitationCompactor,
        EvidenceCompressor,
        PackedEvidence,
        RerankStrategy,
    )
    from taozhi.domain.rag_strategies import (
        DeterministicAnswerVerifier,
        RoundRobinEvidenceCompressor,
        TopSlotCitationCompactor,
    )
    from taozhi.infrastructure.knowledge.retriever import BgeRerankStrategy

    class _StubCompressor:
        """最小证据压缩替身桩。"""

        def pack(self, evidence, *, quote_cap, budget_tokens, profile):
            """返回固定格式压缩结果。"""
            return PackedEvidence(text="stub", count=len(evidence), tokens=1)

    class _StubVerifier:
        """最小答案核验替身桩。"""

        def verify(self, question, answer, evidence):
            """返回通过核验报告。"""
            return {"ok": True, "used_indices": [0], "issues": [], "conflicts": []}

    class _StubReranker:
        """最小精排策略替身桩。"""

        def score(self, query, passages):
            """返回递减模拟分数。"""
            return [1.0 / (idx + 1) for idx in range(len(passages))]

    assert isinstance(RoundRobinEvidenceCompressor(), EvidenceCompressor)
    assert isinstance(DeterministicAnswerVerifier(), AnswerVerifier)
    assert isinstance(TopSlotCitationCompactor(), CitationCompactor)
    assert isinstance(BgeRerankStrategy(), RerankStrategy)
    assert isinstance(_StubCompressor(), EvidenceCompressor)
    assert isinstance(_StubVerifier(), AnswerVerifier)
    assert isinstance(_StubReranker(), RerankStrategy)


def test_research_pluggable_strategy_protocols():
    """Agent 调研上下文压缩、证据投影与研报合成默认策略及无继承替身桩均满足领域端口协议。"""
    from taozhi.application.research.strategies import (
        BudgetResearchContextCompressor,
        DefaultEvidenceProjector,
        StructuredReportSynthesizer,
    )
    from taozhi.domain.interfaces.agent_runtime import (
        EvidenceProjector,
        ReportSynthesizer,
        ResearchContextCompressor,
        ResearchStrategies,
        configure_research_strategies,
        get_research_strategies,
    )

    class _StubResearchCompressor:
        """最小调研上下文压缩替身桩。"""

        def compress(
            self, active_evidence, *, working_block, memory_block, settings, hooks, profile
        ):
            """返回空压缩结果。"""
            return None, {}, ""

    class _StubProjector:
        """最小证据投影替身桩。"""

        def build_evidence(self, **kwargs):
            """返回最小证据字典。"""
            return {"evidence_id": kwargs.get("evidence_id", "")}

        def build_transition(self, **kwargs):
            """返回最小审计跃迁字典。"""
            return {"agent_id": kwargs.get("agent_id", "")}

    class _StubSynthesizer:
        """最小研报合成替身桩。"""

        def build_evidence_payload(self, active_ev):
            """透传空载荷。"""
            return list(active_ev)

        def render_fallback_report(self, keyword, evidence, error_type):
            """产出单行降级正文。"""
            yield f"# {keyword}"

    assert isinstance(BudgetResearchContextCompressor(), ResearchContextCompressor)
    assert isinstance(DefaultEvidenceProjector(), EvidenceProjector)
    assert isinstance(StructuredReportSynthesizer(), ReportSynthesizer)
    assert isinstance(_StubResearchCompressor(), ResearchContextCompressor)
    assert isinstance(_StubProjector(), EvidenceProjector)
    assert isinstance(_StubSynthesizer(), ReportSynthesizer)

    prev = get_research_strategies()
    try:
        custom = ResearchStrategies(
            compressor=_StubResearchCompressor(),
            projector=_StubProjector(),
            synthesizer=_StubSynthesizer(),
        )
        configure_research_strategies(custom)
        assert get_research_strategies() is custom
    finally:
        configure_research_strategies(prev)
