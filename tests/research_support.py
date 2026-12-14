"""研究链路测试替身：原生工具调用脚本与会话装配。"""

from __future__ import annotations

import threading
from typing import Any

from taozhi.domain.ai.types import Model, StreamEvent, ToolCall, UserMessage

_TEST_MODEL = Model(
    id="test-model",
    name="test-model",
    provider="test",
    api="openai-completions",
    base_url="",
    context_window=8192,
    max_tokens=1024,
)


def tool_call(name: str, **arguments: Any) -> tuple[str, str, dict]:
    """构造一个原生工具调用脚本步骤。"""
    return ("tool", name, arguments)


def answer(text: str) -> tuple[str, str]:
    """构造一个纯文本回复脚本步骤。"""
    return ("text", text)


def prompt_text(context: Any) -> str:
    """拼接本轮上下文的全部用户消息文本。"""
    return "\n".join(
        str(message.content) for message in context.messages if isinstance(message, UserMessage)
    )


def _events(step: Any, call_id: str) -> tuple[StreamEvent, ...]:
    """把脚本步骤转换成原生事件流。"""
    if step is None:
        return (StreamEvent(type="done"),)
    if step[0] == "text":
        return (StreamEvent(type="text_delta", delta=step[1] or ""), StreamEvent(type="done"))
    call = ToolCall(id=call_id, name=step[1], arguments=dict(step[2]))
    return (StreamEvent(type="tool_call", tool_call=call), StreamEvent(type="done"))


def scripted(
    mock_llm: Any,
    *,
    lead: Any = None,
    subagent: Any = None,
    quick: Any = None,
) -> Any:
    """给替身模型挂载按角色分派的原生工具调用脚本。

    Args:
        mock_llm: 替身模型客户端。
        lead: Lead 脚本：步骤列表或 ``(context, index) -> 步骤`` 的可调用对象。
        subagent: 子智能体脚本，形式同上。
        quick: 速答脚本，形式同上。

    Returns:
        挂载脚本后的同一替身。
    """
    scripts = {"lead": lead, "subagent": subagent, "quick": quick}
    counters = {"lead": 0, "subagent": 0, "quick": 0}
    lock = threading.Lock()
    mock_llm.model = _TEST_MODEL
    mock_llm.contexts = []
    serial = {"value": 0}

    def role_of(context: Any) -> str:
        """按本轮工具集与系统提示判定 Agent 角色。"""
        names = {tool.name for tool in context.tools}
        if "finalize_report" in names:
            return "lead"
        if context.system_prompt and "速答" in context.system_prompt:
            return "quick"
        return "subagent"

    def stream(context: Any):
        """按上下文角色选择脚本并产出事件流。"""
        mock_llm.contexts.append(context)
        role = role_of(context)
        with lock:
            script = scripts[role]
            index = counters[role]
            counters[role] = index + 1
            serial["value"] += 1
            call_id = f"call_{serial['value']}"
        if script is None:
            yield StreamEvent(type="done")
            return
        step = (
            script(context, index)
            if callable(script)
            else (script[index] if index < len(script) else None)
        )
        yield from _events(step, call_id)

    mock_llm.stream.side_effect = stream
    return mock_llm


__all__ = ["answer", "prompt_text", "scripted", "tool_call"]
