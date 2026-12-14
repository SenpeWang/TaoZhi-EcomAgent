"""FallbackProvider 的通道回落契约测试。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from taozhi.domain.ai.types import Context, Model, StreamEvent
from taozhi.infrastructure.ai.fallback import FallbackProvider


@dataclass
class _Provider:
    """按预置事件返回的 Provider 桩。"""

    id: str
    events: tuple[StreamEvent, ...]

    def models(self) -> tuple[Model, ...]:
        """返回空模型目录，仅用于构造。"""
        return ()

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """返回预置事件。"""
        yield from self.events


_DEFAULT = Model(
    id="default",
    name="Default",
    provider="taozhi",
    api="openai-completions",
    base_url="",
    context_window=8192,
    max_tokens=1024,
)
_ACTUAL = Model(
    id="actual",
    name="Actual",
    provider="p1",
    api="openai-completions",
    base_url="",
    context_window=8192,
    max_tokens=1024,
)


def test_falls_back_when_first_provider_errors() -> None:
    """首选通道首事件 error 时切到下一通道。"""
    first = _Provider(
        "p1",
        (
            StreamEvent(type="error", error="rate limit"),
            StreamEvent(type="done", error="rate limit"),
        ),
    )
    second = _Provider("p2", (StreamEvent(type="text_delta", delta="ok"), StreamEvent(type="done")))
    provider = FallbackProvider(
        id="taozhi",
        model=_DEFAULT,
        entries=((first, _ACTUAL), (second, _ACTUAL)),
    )
    events = list(provider.stream(_DEFAULT, Context(system_prompt="sys")))
    assert [event.type for event in events] == ["text_delta", "done"]
    assert events[0].delta == "ok"


def test_all_providers_fail_emits_error() -> None:
    """全部通道失败时发 error + done，不抛出。"""
    first = _Provider(
        "p1", (StreamEvent(type="error", error="a"), StreamEvent(type="done", error="a"))
    )
    second = _Provider(
        "p2", (StreamEvent(type="error", error="b"), StreamEvent(type="done", error="b"))
    )
    provider = FallbackProvider(
        id="taozhi", model=_DEFAULT, entries=((first, _ACTUAL), (second, _ACTUAL))
    )
    events = list(provider.stream(_DEFAULT, Context(system_prompt="sys")))
    assert events[0].type == "error"
    assert events[-1].type == "done"
    assert "b" in (events[-1].error or "")
