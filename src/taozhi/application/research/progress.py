"""调研 Agent 进度信标的统一文案与推进口径。"""

from __future__ import annotations

from .hooks import RuntimeHooks, bump_progress, emit_progress


def agent_started(hooks: RuntimeHooks, role: str, *, goal: str = "") -> None:
    """广播 Agent 启动信标。

    Args:
        hooks: 本次运行的运行时回调。
        role: Agent 展示名。
        goal: 本次任务目标；省略时输出通用启动文案。
    """
    if goal:
        emit_progress(hooks, f"[agent_start] 启动「{role}」· 目标：{goal}")
    else:
        emit_progress(hooks, f"[agent_start] 启动「{role}」")


def agent_finished(
    hooks: RuntimeHooks,
    role: str,
    status: str,
    elapsed: float,
    *,
    stage: str = "完成阶段分析",
    percent: int | None = None,
) -> None:
    """广播 Agent 结束信标。

    Args:
        hooks: 本次运行的运行时回调。
        role: Agent 展示名。
        status: 证据状态（ok/empty/error）。
        elapsed: 本次运行耗时（秒）。
        stage: 结束阶段文案。
        percent: 目标进度百分比，省略时沿用当前进度。
    """
    emit_progress(
        hooks, f"[agent_end] 「{role}」{stage} · 状态：{status}（耗时 {elapsed}s）", percent
    )


def tool_started(hooks: RuntimeHooks, role: str, tool: str) -> None:
    """广播工具调用开始信标。

    Args:
        hooks: 本次运行的运行时回调。
        role: Agent 展示名。
        tool: 工具名。
    """
    bump_progress(hooks, 5, 70, f"[tool_execution_start] [{role}] 调用工具 {tool}")


def tool_finished(hooks: RuntimeHooks, role: str, tool: str, summary: str) -> None:
    """广播工具调用完成信标。

    Args:
        hooks: 本次运行的运行时回调。
        role: Agent 展示名。
        tool: 工具名。
        summary: 工具回执摘要。
    """
    bump_progress(hooks, 8, 75, f"[tool_execution_end] [{role}] {tool} 采集完成 · {summary}")


__all__ = ["agent_finished", "agent_started", "tool_finished", "tool_started"]
