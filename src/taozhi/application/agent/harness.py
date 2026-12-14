"""业务 Agent 运行层：工具账本与统一的原生工具调用执行入口。"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from taozhi.domain.ai.provider import AgentModelSession
from taozhi.domain.tool_result import ToolOutcome

from .contracts import (
    AgentResult,
    AgentTool,
    BeforeTurnHook,
    TurnContextBuilder,
    UnknownToolHandler,
)
from .loop import Agent


def summarize_outcome(outcome: ToolOutcome) -> str:
    """生成工具回执的单行摘要。

    Args:
        outcome: 工具回执。

    Returns:
        供进度信标与审计记录复用的单行摘要。
    """
    if outcome.status != "ok":
        return f"状态={outcome.status}: {outcome.error_reason or '无匹配数据'}"
    return f"提取 {outcome.data_count} 条结果 (耗时 {outcome.elapsed}s)"


@dataclass(frozen=True)
class ToolExecution:
    """一次工具执行的客观结果。"""

    name: str
    parameters: Mapping[str, Any]
    status: str
    summary: str = ""
    data_count: int = 0
    dispatched: bool = True
    elapsed: float = 0.0

    @property
    def failed(self) -> bool:
        """是否属于失败类状态。"""
        return self.status in ("error", "timeout", "cancelled")

    @property
    def succeeded(self) -> bool:
        """是否成功返回。"""
        return self.status == "ok"


class ToolLedger:
    """一次业务 Agent 运行的工具账本与客观缺口清单。"""

    def __init__(self) -> None:
        """初始化空账本。"""
        self._lock = threading.RLock()
        self.executions: list[ToolExecution] = []
        self.gaps: list[str] = []

    def record_outcome(
        self,
        outcome: ToolOutcome,
        parameters: Mapping[str, Any],
        *,
        summary: str = "",
        dispatched: bool | None = None,
    ) -> ToolExecution:
        """登记一次 MCP 工具回执。

        Args:
            outcome: 工具回执。
            parameters: 本次调用参数。
            summary: 自定义摘要；省略时按回执生成。
            dispatched: 自定义派发状态；省略时取回执值。

        Returns:
            写入账本的执行记录。
        """
        execution = ToolExecution(
            name=outcome.tool_name,
            parameters=dict(parameters),
            status=outcome.status,
            summary=summary or summarize_outcome(outcome),
            data_count=outcome.data_count,
            dispatched=outcome.dispatched if dispatched is None else dispatched,
            elapsed=outcome.elapsed,
        )
        with self._lock:
            self.executions.append(execution)
        return execution

    def record(self, execution: ToolExecution) -> ToolExecution:
        """登记一次已构造的执行结果。

        Args:
            execution: 执行结果。

        Returns:
            写入账本的执行记录。
        """
        with self._lock:
            self.executions.append(execution)
        return execution

    def note_gap(self, text: str) -> None:
        """登记一条客观缺口说明。"""
        if text:
            with self._lock:
                self.gaps.append(text)

    def counts(self) -> dict[str, int]:
        """按工具名统计调用次数。"""
        counts: dict[str, int] = {}
        with self._lock:
            for execution in self.executions:
                counts[execution.name] = counts.get(execution.name, 0) + 1
        return counts


class AgentHarness:
    """一次业务 Agent 运行的唯一入口：工具账本 + 原生工具调用循环。"""

    def __init__(self, *, ledger: ToolLedger | None = None) -> None:
        """初始化 Harness。

        Args:
            ledger: 复用的工具账本，省略时新建。
        """
        self.ledger = ledger or ToolLedger()

    def run(
        self,
        *,
        session: AgentModelSession,
        tools: tuple[AgentTool, ...],
        prompt: str,
        max_turns: int,
        system_prompt: str = "",
        turn_context: TurnContextBuilder | None = None,
        before_turn: BeforeTurnHook | None = None,
        on_unknown_tool: UnknownToolHandler | None = None,
    ) -> AgentResult:
        """按统一配置运行一次业务 Agent。

        Args:
            session: 原生工具调用模型会话。
            tools: 注册工具。
            prompt: 初始用户消息。
            max_turns: turn 预算。
            system_prompt: 系统提示词。
            turn_context: 逐轮上下文构建器。
            before_turn: 轮前检查钩子。
            on_unknown_tool: 未注册工具兜底。

        Returns:
            Agent 运行结果。
        """
        agent = Agent(
            model=session.model,
            stream_fn=lambda model, context: session.stream(context),
            system_prompt=system_prompt,
            tools=tools,
            turn_context=turn_context,
            before_turn=before_turn,
            on_unknown_tool=on_unknown_tool,
            max_turns=max_turns,
        )
        return agent.prompt(prompt)


__all__ = ["AgentHarness", "ToolExecution", "ToolLedger", "summarize_outcome"]
