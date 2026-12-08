"""从供应商流中提取可展示的正文，并在一次端点尝试内合并细碎增量。"""
from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Iterator
from itertools import chain
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

from .deadline import ModelDeadlineExceeded
from .usage import extract_usage

_THINK_TAG = re.compile(r"</?think(?:ing)?>", re.IGNORECASE)
_TAG_PREFIXES = {tag[:i] for tag in (" thinking", "", "<thinking>", "</thinking>") for i in range(1, len(tag))}


class OutputDeliveryError(RuntimeError):
    """正文事件未能持久交付，保留原始异常给任务执行方。"""


def _public_content(chunks: Iterable[str]) -> Iterator[str]:
    """忽略可能跨分片的思考区段，仅输出已确定可展示的字符。"""
    pending = ""
    depth = 0
    for chunk in chunks:
        text = pending + chunk
        pending = ""
        last_open = text.rfind("<")
        if last_open >= 0 and text[last_open:].lower() in _TAG_PREFIXES:
            text, pending = text[:last_open], text[last_open:]
        offset = 0
        for match in _THINK_TAG.finditer(text):
            if depth == 0 and offset < match.start():
                yield text[offset:match.start()]
            depth = max(0, depth - 1) if match.group().startswith("</") else depth + 1
            offset = match.end()
        if depth == 0 and offset < len(text):
            yield text[offset:]
    if depth == 0 and pending:
        yield pending


def _unwrap_markdown(parts: Iterator[str]) -> Iterator[str]:
    """移除包裹整篇报告的代码围栏，同时保留正文中的 Markdown 代码块。"""
    opening = ""
    for part in parts:
        opening = (opening + part).lstrip()
        if "```".startswith(opening):
            continue
        if not opening.startswith("```"):
            yield opening
            yield from parts
            return
        if "\n" in opening:
            break
    else:
        if opening and not opening.startswith("```"):
            yield opening
        return
    candidate: list[str] = []
    line_start = True
    for part in chain((opening.partition("\n")[2],), parts):
        visible = []
        for char in part:
            if line_start and char in " `\t\r\n":
                candidate.append(char)
                continue
            visible.extend(candidate)
            candidate.clear()
            visible.append(char)
            line_start = char == "\n"
        if visible:
            yield "".join(visible)
    tail = "".join(candidate)
    if tail and tail.strip() != "```":
        yield tail


def _cancel_chunks(messages: Iterable[Any]) -> Iterator[Any]:
    """顺序产出消息分片；关闭流时回收底层迭代器。

    Args:
        messages: 供应商消息流。

    Yields:
        单个消息分片。
    """
    iterator = iter(messages)
    try:
        for message in iterator:
            yield message
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()


def _raise_if_expired(messages: Iterable[Any], deadline: float | None) -> Iterator[Any]:
    """把可选的墙钟截止检查包在分片迭代外层。

    Args:
        messages: 供应商消息流。
        deadline: monotonic 截止时刻；None 表示不限制。

    Yields:
        未过期的消息分片。

    Raises:
        ModelDeadlineExceeded: 超过调用预算。
    """
    for message in _cancel_chunks(messages):
        if deadline is not None and time.monotonic() > deadline:
            raise ModelDeadlineExceeded("流式正文超过模型调用预算")
        yield message


def _record_chunk(message: Any, usage: dict[str, int], state: dict[str, str]) -> list[str]:
    """累计分片用量与结束原因，并返回该分片可见的文本块。

    Args:
        message: 单个消息分片。
        usage: 累计用量字典。
        state: 记录 finish_reason 的共享状态。

    Returns:
        本分片的文本块列表。
    """
    for key, count in extract_usage(message).items():
        usage[key] += count
    metadata = getattr(message, "response_metadata", {}) or {}
    if isinstance(metadata, dict) and metadata.get("finish_reason"):
        state["finish_reason"] = str(metadata["finish_reason"])
    content = message.content
    if isinstance(content, str):
        return [content]
    blocks: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, str):
                blocks.append(block)
            elif isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                blocks.append(block["text"])
    return blocks


def stream_answer(
    messages: Iterable[BaseMessage], on_delta: Callable[[str], None], on_reset: Callable[[], None],
    *, deadline: float | None = None,
) -> AIMessage:
    """转发单次模型尝试的可见文本和真实用量，在中断时撤回该次草稿。

    Args:
        messages: 供应商消息流。
        on_delta: 正文增量交付回调。
        on_reset: 中断时撤回本次草稿的回调。
        deadline: 可选的 monotonic 截止时刻。

    Returns:
        聚合后的模型消息。

    Raises:
        OutputDeliveryError: 正文增量交付或草稿撤回失败。
        ModelDeadlineExceeded: 超过调用预算。
    """
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    state = {"finish_reason": ""}

    def text_chunks() -> Iterator[str]:
        """迭代模型消息流，累加真实 token 用量并按顺序产出文本片段。

        Yields:
            模型输出文本片段。
        """
        for message in _raise_if_expired(messages, deadline):
            yield from _record_chunk(message, usage, state)

    parts: list[str] = []
    pending = ""
    last_flush: float | None = None
    trailing_space = ""

    def publish(delta: str) -> None:
        """把一段可见文本增量交付给调用方。

        Args:
            delta: 本次要交付的文本片段。

        Raises:
            OutputDeliveryError: 下游提交失败时抛出。
        """
        try:
            on_delta(delta)
        except Exception as exc:
            raise OutputDeliveryError("正文增量交付失败") from exc

    try:
        for piece in _unwrap_markdown(_public_content(text_chunks())):
            piece = trailing_space + piece
            if not parts:
                piece = piece.lstrip()
            fragment = piece.rstrip()
            trailing_space = piece[len(fragment):]
            if not fragment:
                continue
            parts.append(fragment)
            pending += fragment
            now = time.monotonic()
            if last_flush is None or len(pending) >= 512 or now - last_flush >= 0.2:
                publish(pending)
                pending = ""
                last_flush = now
        if pending:
            publish(pending)
    except OutputDeliveryError:
        raise
    except ModelDeadlineExceeded:
        raise
    except Exception:
        if last_flush is not None:
            try:
                on_reset()
            except Exception as exc:
                raise OutputDeliveryError("撤回模型草稿失败") from exc
        raise
    return AIMessage(
        content="".join(parts),
        response_metadata={"token_usage": usage, "finish_reason": state["finish_reason"]},
    )


def collect_stream(messages: Iterable[BaseMessage], *, deadline: float | None = None) -> AIMessage:
    """不交付增量时收集流式正文、真实用量与结束原因。

    Args:
        messages: 供应商消息流。
        deadline: 可选的 monotonic 截止时刻。

    Returns:
        聚合后的模型消息。

    Raises:
        ModelDeadlineExceeded: 超过调用预算。
    """
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    state = {"finish_reason": ""}
    parts: list[str] = []
    for message in _raise_if_expired(messages, deadline):
        parts.extend(_record_chunk(message, usage, state))
    return AIMessage(
        content="".join(parts),
        response_metadata={"token_usage": usage, "finish_reason": state["finish_reason"]},
    )