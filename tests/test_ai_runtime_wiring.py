"""AI 运行期接线、观测计数、配置透传与鉴权延迟加载单元测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from taozhi.application.orchestration.controller import detect_rewrite_deadlock
from taozhi.application.research.hooks import RuntimeHooks
from taozhi.domain import observability
from taozhi.domain.ai.types import AssistantMessage, Context, Model, StreamEvent, Usage
from taozhi.infrastructure.ai.catalog import build_default_fallback
from taozhi.infrastructure.ai.fallback import FallbackProvider
from taozhi.infrastructure.ai.openai_compatible import OpenAICompatibleProvider, ProviderConfig
from taozhi.infrastructure.ai.runtime import AiAgentModelSession, AiModelClient
from taozhi.infrastructure.rag.adapters import LLMModelGateway


def _model(provider: str = "taozhi") -> Model:
    """构造测试模型。"""
    return Model(
        id="test-model",
        name="Test",
        provider=provider,
        api="openai-completions",
        base_url="https://example.test/v1",
        context_window=8192,
        max_tokens=1024,
    )


class _StubProvider:
    """按预设事件/消息返回并记录请求的 Provider 桩。"""

    def __init__(self, pid: str, *, events=(), message: AssistantMessage | None = None) -> None:
        self.id = pid
        self._events = events
        self._message = message
        self.contexts: list[Context] = []

    def models(self):
        """返回空模型目录。"""
        return ()

    def stream(self, model, context):
        """记录上下文并返回预设流事件。"""
        self.contexts.append(context)
        yield from self._events

    def complete(self, model, context):
        """记录上下文并返回预设完成消息。"""
        self.contexts.append(context)
        if self._message is not None:
            return self._message
        return AssistantMessage(content="ok")


def test_ai_model_client_wires_on_attempt_on_reset_max_tokens_and_observability() -> None:
    """AiModelClient 必须触发 on_attempt、在流中断时触发 on_reset 并记录错误与 JSON 重试。"""
    observability.reset()
    try:
        hooks = RuntimeHooks()
        p_fail = _StubProvider(
            "bailian",
            events=(
                StreamEvent(type="text_delta", delta="半截草稿"),
                StreamEvent(type="error", error="boom"),
            ),
        )
        fb = FallbackProvider(id="taozhi", model=_model(), entries=((p_fail, _model("bailian")),))

        class _Reg:
            """最小注册表桩。"""

            def stream(self, model, context):
                """转发流。"""
                return fb.stream(model, context)

            def complete(self, model, context):
                """转发完成。"""
                return fb.complete(model, context)

        resets = []
        deltas = []
        client = AiModelClient(
            _Reg(), _model(), on_attempt=hooks.model_call_observer("research.synthesizer")
        )
        with observability.usage_scope() as usage:
            with pytest.raises(RuntimeError, match="boom"):
                client.chat(
                    "hi",
                    tier="strong",
                    max_tokens=512,
                    allow_overseas=False,
                    on_delta=deltas.append,
                    on_reset=lambda: resets.append("reset"),
                )
        assert deltas == ["半截草稿"]
        assert resets == ["reset"]
        assert hooks.model_calls == 1
        assert p_fail.contexts[0].max_tokens == 512
        assert p_fail.contexts[0].allow_overseas is False
        assert usage.llm_errors == 1
        assert observability.snapshot()["llm.errors.strong"] == 1.0
    finally:
        observability.reset()


def test_failover_and_json_retry_counters_are_recorded() -> None:
    """通道回落和 JSON 重试必须准确累加到 UsageAccumulator 与全局指标。"""
    observability.reset()
    try:
        overseas = _StubProvider(
            "sensenova_overseas", message=AssistantMessage(content="should skip")
        )
        primary = _StubProvider(
            "bailian", message=AssistantMessage(stop_reason="error", error="down")
        )
        secondary = _StubProvider(
            "dots",
            message=AssistantMessage(
                content='{"ok": true}',
                usage=Usage(input_tokens=10, output_tokens=5, total_tokens=15),
            ),
        )
        fb = FallbackProvider(
            id="taozhi",
            model=_model(),
            entries=(
                (overseas, _model("bailian")),
                (primary, _model("bailian")),
                (secondary, _model("dots")),
            ),
        )

        class _Models:
            """最小 Models 桩。"""

            def __init__(self) -> None:
                self._calls = 0

            def get_model(self, provider_id, model_id):
                """返回默认模型。"""
                return _model()

            def complete(self, model, context):
                """首轮返回非法 JSON，次轮走回落返回合法 JSON。"""
                self._calls += 1
                if self._calls == 1:
                    return AssistantMessage(
                        content="not-json", usage=Usage(input_tokens=4, output_tokens=2)
                    )
                return fb.complete(model, context)

            def stream(self, model, context):
                """转发流。"""
                return fb.stream(model, context)

        gateway = LLMModelGateway(models=_Models())
        with observability.usage_scope() as usage:
            parsed = gateway.chat_json([{"role": "user", "content": "q"}], schema=None, tier="fast")
        assert parsed == {"ok": True}
        assert overseas.contexts == []
        assert usage.failovers == 1
        assert usage.json_parse_attempts == 2
        assert usage.json_retries == 1
        assert observability.snapshot()["llm.failovers.total"] == 1.0

        client = AiModelClient(fb, _model())
        assert client.chat("hello", allow_overseas=False) == '{"ok": true}'
        assert len(overseas.contexts) == 0
    finally:
        observability.reset()


def test_agent_session_records_error_and_failover() -> None:
    """AiAgentModelSession 在流错误或回落时必须登记错误与 failover 计数。"""
    observability.reset()
    try:
        first = _StubProvider("p1", events=(StreamEvent(type="error", error="rate limit"),))
        second = _StubProvider(
            "p2",
            events=(
                StreamEvent(type="text_delta", delta="ok"),
                StreamEvent(type="done", usage=Usage(input_tokens=3, output_tokens=2)),
            ),
        )
        fb = FallbackProvider(
            id="taozhi", model=_model(), entries=((first, _model("p1")), (second, _model("p2")))
        )
        session = AiAgentModelSession(fb, _model(), tier="strong")
        with observability.usage_scope() as usage:
            events = list(session.stream(Context(system_prompt="sys")))
        assert [e.type for e in events] == ["text_delta", "done"]
        assert usage.failovers == 1
        assert observability.snapshot()["llm.calls.strong"] == 1.0
    finally:
        observability.reset()


def test_catalog_wires_llm_timeout_and_openai_provider_forwards_max_tokens() -> None:
    """Settings.llm_timeout 必须传入 ProviderConfig.timeout，且 Context.max_tokens 透传给请求。"""
    settings = SimpleNamespace(
        model="m-default",
        base_url="https://cn.example/v1",
        api_key="cn-key",
        bailian_base_url="",
        bailian_api_key="",
        bailian_model="",
        sensenova_overseas_base_url="",
        sensenova_overseas_api_key="",
        sensenova_overseas_model="",
        dots_base_url="",
        dots_api_key="",
        dots_model="",
        sensenova_cn_secondary_api_key="",
        llm_max_tokens=4096,
        llm_timeout=77,
        llm_call_budget_seconds=120.0,
    )
    fb = build_default_fallback(settings)
    provider, _ = fb._entries[0]
    assert provider._config.timeout == 77.0

    captured = {}

    class _Completions:
        """捕获请求参数。"""

        def create(self, **kwargs):
            """记录请求。"""
            captured.update(kwargs)
            return iter([])

    p = OpenAICompatibleProvider(
        ProviderConfig(
            id="fake", name="Fake", base_url="https://fake", api_key="k", models=(_model(),)
        ),
        client_factory=lambda: SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
    )
    list(p.stream(_model(), Context(system_prompt="sys", max_tokens=333)))
    assert captured["max_tokens"] == 333


def test_config_loads_runtime_job_limits_from_env(monkeypatch) -> None:
    """load_config 必须读取 ECOM_TASK_TIMEOUT 等 5 个任务运行限制环境变量。"""
    from taozhi.config import load_config

    monkeypatch.setenv("ECOM_MODE", "test")
    monkeypatch.setenv("ECOM_TASK_TIMEOUT", "900")
    monkeypatch.setenv("ECOM_LEASE_SECONDS", "60")
    monkeypatch.setenv("ECOM_MAX_ATTEMPTS", "5")
    monkeypatch.setenv("ECOM_MAX_MODEL_CALLS", "9")
    monkeypatch.setenv("ECOM_MAX_PENDING", "88")
    cfg = load_config()
    assert cfg.task_timeout == 900
    assert cfg.lease_seconds == 60
    assert cfg.max_attempts == 5
    assert cfg.max_model_calls == 9
    assert cfg.max_pending == 88


def test_detect_rewrite_deadlock_and_auth_lazy_cookie() -> None:
    """纯函数改写死锁检测与 auth 延迟解析 Cookie 名称正常工作。"""
    assert detect_rewrite_deadlock("", ["hello"]) is True
    assert detect_rewrite_deadlock("wireless earbuds", ["wireless earbuds"]) is True
    assert detect_rewrite_deadlock("1688 wholesale price", ["consumer reviews"]) is False

    from taozhi.interface import auth as auth_mod

    assert auth_mod.session_cookie_name().startswith("ecom_session_")
    assert auth_mod.csrf_cookie_name().startswith("ecom_csrf_")
