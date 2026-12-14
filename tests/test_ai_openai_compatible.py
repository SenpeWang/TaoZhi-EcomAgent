"""OpenAI-compatible Provider 的事件流与错误归一测试。"""

from __future__ import annotations

from types import SimpleNamespace

from taozhi.domain.ai.types import Context, Model, Tool, UserMessage
from taozhi.infrastructure.ai.openai_compatible import OpenAICompatibleProvider, ProviderConfig


def _model() -> Model:
    """构造测试模型。"""
    return Model(
        id="m1",
        name="M1",
        provider="fake",
        api="openai-completions",
        base_url="http://fake",
        context_window=8192,
        max_tokens=1024,
    )


def _chunk(content=None, tool_calls=None, finish_reason=None):
    """构造单个 OpenAI chunk。"""
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content=content, tool_calls=tool_calls),
                finish_reason=finish_reason,
            )
        ],
        usage=None,
    )


class _Completions:
    """记录请求并返回预置 chunk。"""

    def __init__(self, chunks):
        self.chunks = chunks
        self.requests = []

    def create(self, **kwargs):
        """记录请求参数并返回 chunk 迭代器。"""
        self.requests.append(kwargs)
        return iter(self.chunks)


class _Client:
    """OpenAI 客户端桩。"""

    def __init__(self, completions):
        self.chat = SimpleNamespace(completions=completions)


def _provider(chunks):
    """构造 provider 与请求记录。"""
    completions = _Completions(chunks)
    provider = OpenAICompatibleProvider(
        ProviderConfig(
            id="fake", name="Fake", base_url="http://fake", api_key="k", models=(_model(),)
        ),
        client_factory=lambda: _Client(completions),
    )
    return provider, completions


def test_text_stream_and_usage() -> None:
    """文本增量与 usage 归一为 StreamEvent。"""
    provider, completions = _provider(
        [
            _chunk("你"),
            _chunk("好"),
            SimpleNamespace(
                choices=[],
                usage=SimpleNamespace(
                    prompt_tokens=10,
                    completion_tokens=2,
                    total_tokens=12,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=4),
                ),
            ),
        ]
    )
    events = list(
        provider.stream(_model(), Context(system_prompt="sys", messages=(UserMessage("hi"),)))
    )
    assert [event.type for event in events] == ["text_delta", "text_delta", "done"]
    assert events[0].delta == "你"
    assert events[-1].usage.input_tokens == 10
    assert events[-1].usage.cache_read_tokens == 4
    request = completions.requests[0]
    assert request["messages"][0] == {"role": "system", "content": "sys"}
    assert request["stream"] is True


def test_tool_call_is_emitted_after_stream() -> None:
    """分片工具调用聚合为单个 tool_call 事件。"""
    calls = [
        SimpleNamespace(
            index=0, id="c1", function=SimpleNamespace(name="search", arguments='{"q":')
        )
    ]
    second = [
        SimpleNamespace(index=0, id=None, function=SimpleNamespace(name=None, arguments='"x"}'))
    ]
    provider, _ = _provider(
        [
            _chunk(tool_calls=calls),
            _chunk(tool_calls=second, finish_reason="tool_calls"),
            SimpleNamespace(choices=[], usage=None),
        ]
    )
    events = list(
        provider.stream(
            _model(),
            Context(
                system_prompt="sys",
                messages=(),
                tools=(Tool(name="search", description="search", parameters={"type": "object"}),),
            ),
        )
    )
    tool_events = [event for event in events if event.type == "tool_call"]
    assert len(tool_events) == 1
    assert tool_events[0].tool_call.name == "search"
    assert tool_events[0].tool_call.arguments == {"q": "x"}


def test_provider_error_is_encoded_in_stream() -> None:
    """请求异常必须变成 error + done 事件，不向外抛出。"""
    completions = _Completions([])

    def boom(**_kwargs):
        """模拟上游请求失败。"""
        raise RuntimeError("upstream down")

    completions.create = boom
    provider = OpenAICompatibleProvider(
        ProviderConfig(
            id="fake", name="Fake", base_url="http://fake", api_key="k", models=(_model(),)
        ),
        client_factory=lambda: _Client(completions),
    )
    events = list(provider.stream(_model(), Context(system_prompt="sys", messages=())))
    assert [event.type for event in events] == ["error", "done"]
    assert "upstream down" in events[0].error


def test_complete_uses_openai_sdk_for_text_tool_calls_and_errors() -> None:
    """complete 通过官方 SDK 路径处理文本、畸形工具参数自纠与异常收口。"""
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content="已检查",
                    tool_calls=[
                        SimpleNamespace(
                            id="call_ok",
                            function=SimpleNamespace(name="search", arguments='{"q": "pd"}'),
                        ),
                        SimpleNamespace(
                            id="call_bad",
                            function=SimpleNamespace(name="search", arguments="{bad json"),
                        ),
                    ],
                ),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=20,
            completion_tokens=6,
            total_tokens=26,
            prompt_tokens_details=SimpleNamespace(cached_tokens=8),
        ),
    )
    provider, completions = _provider([])
    completions.create = lambda **kwargs: completions.requests.append(kwargs) or response
    msg = provider.complete(_model(), Context(system_prompt="sys", messages=(UserMessage("hi"),)))
    assert completions.requests[0]["stream"] is False
    assert "stream_options" not in completions.requests[0]
    assert msg.stop_reason == "tool_calls"
    assert msg.content == "已检查"
    assert msg.usage.input_tokens == 20 and msg.usage.cache_read_tokens == 8
    assert msg.tool_calls[0].arguments == {"q": "pd"}
    assert "__malformed_json__" in msg.tool_calls[1].arguments

    completions.create = lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("sdk boom"))
    err = provider.complete(_model(), Context(system_prompt="sys", messages=()))
    assert err.stop_reason == "error"
    assert "sdk boom" in err.error
