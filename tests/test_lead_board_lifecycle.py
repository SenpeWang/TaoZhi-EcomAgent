"""Lead Board 子智能体线程生命周期：守护线程、取消与有界关闭。"""

from __future__ import annotations

import threading
import time

import pytest

from taozhi.application.research import lead_board
from taozhi.application.research.hooks import RuntimeHooks
from taozhi.application.research.lead_board import LeadBoard
from taozhi.domain.research import ResearchBudget, SubagentTaskSpec

THREAD_PREFIX = "research-team"


def _task(task_id: str) -> SubagentTaskSpec:
    """构造一个子智能体任务规约。

    Args:
        task_id: 任务编号。

    Returns:
        子智能体任务规约。
    """
    return SubagentTaskSpec(task_id=task_id, role="research.market_intelligence", goal="采集证据")


def _state() -> dict:
    """构造 LeadBoard 所需的最小图状态。

    Returns:
        图状态字典。
    """
    return {
        "evidence_pool": [],
        "invalidated_evidence_ids": [],
        "audit_trail": [],
        "steering_inbox": [],
        "steering_event_ids": [],
        "outline": [],
        "artifacts": [],
        "report": "",
        "system_status": "RUNNING",
        "stop_reason": "continue",
        "cancelled": False,
        "decision_reason": "",
        "working_memory": {},
        "long_term_memory": [],
        "compactions": [],
        "context_stats": {},
        "coordinator_tool_calls": 0,
    }


def _board(*, hooks: RuntimeHooks | None = None, join_seconds: float | None = None) -> LeadBoard:
    """构造 LeadBoard。

    Args:
        hooks: 运行时回调。
        join_seconds: 关闭时等待子智能体退出的秒数。

    Returns:
        LeadBoard 实例。
    """
    return LeadBoard(
        state=_state(),
        budget=ResearchBudget(max_parallel_subagents=2, timeout_seconds=30),
        hooks=hooks or RuntimeHooks(),
        join_seconds=join_seconds,
    )


def _team_threads() -> list[threading.Thread]:
    """返回当前存活的 research-team 线程。

    Returns:
        存活线程列表。
    """
    return [
        thread
        for thread in threading.enumerate()
        if thread.name.startswith(THREAD_PREFIX) and thread.is_alive()
    ]


def _wait_gone(timeout: float = 3.0) -> None:
    """等待全部 research-team 线程退出。

    Args:
        timeout: 最长等待秒数。
    """
    deadline = time.monotonic() + timeout
    for thread in _team_threads():
        thread.join(max(0.0, deadline - time.monotonic()))


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    """轮询等待条件成立。

    Args:
        predicate: 条件函数。
        timeout: 最长等待秒数。

    Returns:
        条件是否在超时前成立。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_dispatch_spawns_daemon_threads(monkeypatch):
    """派发的子智能体线程必须是守护线程，进程退出时不被解释器 join。"""
    started = threading.Event()

    def stub(state, task, cancel_event, messages, parent_context=None):
        """模拟在跑子智能体，直到被取消。"""
        started.set()
        cancel_event.wait(5)
        return {}

    monkeypatch.setattr(lead_board, "_run_subagent", stub)
    board = _board()
    try:
        board.dispatch([_task("t1")])
        assert _wait_until(lambda: started.is_set())
        threads = _team_threads()
        assert threads
        assert all(thread.daemon for thread in threads)
    finally:
        board.close()
        _wait_gone()


def test_close_cancels_running_subagents_and_releases_threads(monkeypatch):
    """close() 必须取消在跑子智能体、有界等待并让线程退出。"""
    cancelled: list[str] = []

    def stub(state, task, cancel_event, messages, parent_context=None):
        """模拟在跑子智能体，收到取消信号后记录并退出。"""
        cancel_event.wait(5)
        cancelled.append(task.task_id)
        return {}

    monkeypatch.setattr(lead_board, "_run_subagent", stub)
    events: list[str] = []
    board = _board(hooks=RuntimeHooks(emit_fn=lambda stage, progress: events.append(stage)))
    try:
        board.dispatch([_task("t1"), _task("t2")])
        assert _wait_until(lambda: len(_team_threads()) == 2)
        started = time.monotonic()
        board.close()
        elapsed = time.monotonic() - started
        board.close()
    finally:
        _wait_gone()
    assert elapsed < 2.0
    assert sorted(cancelled) == ["t1", "t2"]
    assert _team_threads() == []
    assert any("取消" in stage and "2" in stage for stage in events)


def test_close_is_bounded_and_warns_about_unfinished_subagents(monkeypatch):
    """忽略取消的子智能体不得拖住 close()；未退出数量必须如实上报。"""
    entered = threading.Event()
    release = threading.Event()

    def stub(state, task, cancel_event, messages, parent_context=None):
        """模拟卡在模型调用里、暂时忽略取消信号的子智能体。"""
        entered.set()
        release.wait(5)
        return {}

    monkeypatch.setattr(lead_board, "_run_subagent", stub)
    events: list[str] = []
    board = _board(
        hooks=RuntimeHooks(emit_fn=lambda stage, progress: events.append(stage)), join_seconds=0.05
    )
    try:
        board.dispatch([_task("slow")])
        assert entered.wait(3)
        started = time.monotonic()
        board.close()
        assert time.monotonic() - started < 1.0
        assert any("未退出" in stage for stage in events)
    finally:
        release.set()
        _wait_gone()


@pytest.mark.parametrize("budget", [None, 30.0])
def test_board_budget_defaults_to_settings(monkeypatch, budget):
    """未显式传入 join 预算时从 Settings 读取，显式传入时以入参为准。

    Args:
        budget: 参数化 join 秒数。
    """
    from taozhi.config import get_settings

    expected = get_settings().research_subagent_join_seconds if budget is None else budget
    board = _board(join_seconds=budget)
    assert board.join_seconds == pytest.approx(expected)
