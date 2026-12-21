"""Lead 原生 Team 工具调用循环契约测试（假模型/假 Team 任务板）。"""

from __future__ import annotations

import threading
import time
from unittest.mock import MagicMock

from research_support import scripted, tool_call

from taozhi.application.research import lead_agent, lead_board
from taozhi.application.research.hooks import RuntimeHooks, register_hooks, unregister_hooks
from taozhi.application.research.lead_actions import TeamActions
from taozhi.application.research.lead_board import LeadBoard, RunningSubagent
from taozhi.application.research.schemas import (
    FinalizeReportArguments,
    InterruptAgentArguments,
    LeadSubtaskSchema,
    LeadTaskStepSchema,
)
from taozhi.application.research.task_board import use_task_board
from taozhi.domain.research import ResearchBudget, SubagentTaskSpec


class _Board:
    """记录 Team 任务板调用并模拟认领/完成。"""

    def __init__(self) -> None:
        """初始化记录容器。"""
        self.created: list = []
        self.started: list = []
        self.completed: list = []
        self.failed: list = []
        self.cancelled = 0

    def create_tasks(self, tasks):
        """记录 Lead 创建的 Team 任务。"""
        self.created.extend(tasks)
        return [{"id": task.task_id, "task_key": task.task_id} for task in tasks]

    def create_adhoc(self, **kwargs):
        """记录速答临时任务。"""
        return {"id": "adhoc"}

    def start(self, task_key, owner_agent):
        """记录子智能体认领。"""
        self.started.append((task_key, owner_agent))

    def complete(self, task_key, result):
        """记录子智能体完成。"""
        self.completed.append((task_key, result))

    def fail(self, task_key, error, result=None):
        """记录子智能体失败。"""
        self.failed.append((task_key, error))

    def cancel_incomplete(self):
        """记录取消未完成子任务。"""
        self.cancelled += 1

    def find_completed_artifact(self, signature: str):
        """测试桩默认无历史步骤工件。"""
        return None


def _subtask(goal: str = "采集保温杯评价") -> LeadSubtaskSchema:
    """构造一个 Team 子任务提案。"""
    return LeadSubtaskSchema(
        role="research.market_intelligence",
        goal=goal,
        suggested_tools=["search_web"],
        seed_queries=["保温杯"],
    )


def _child_script():
    """构造子智能体的原生工具调用脚本。"""
    return [
        tool_call("search_web", query="保温杯"),
        tool_call("submit_findings", findings_summary="主流价格 69 元", key_metrics=["69元"]),
    ]


def _state() -> dict:
    """构造 Lead 节点状态。"""
    return {
        "job_id": "job_team",
        "tenant_id": "tenant_test",
        "run_version": 1,
        "conversation_id": "conv_team",
        "hook_run_id": "",
        "keyword": "保温杯",
        "user_query": "调研保温杯",
        "steering_inbox": [],
        "steering_event_ids": [],
        "turn_count": 0,
        "max_turns": 6,
        "max_parallel_subagents": 2,
        "max_subagent_steps": 2,
        "max_coordinator_tool_calls": 0,
        "coordinator_tool_calls": 0,
        "started_at": 0.0,
        "timeout_seconds": 60.0,
        "cancelled": False,
        "stop_reason": "continue",
        "outline": [],
        "evidence_pool": [],
        "invalidated_evidence_ids": [],
        "audit_trail": [],
        "artifacts": [],
        "report": "",
        "system_status": "RUNNING",
        "long_term_memory": [],
        "working_memory": {},
        "compactions": [],
        "context_stats": {},
    }


def test_lead_team_tool_loop(research_llm):
    """Lead 通过原生 Team 工具创建任务、派发/等待/联系子智能体并收敛交付。"""
    board = _Board()
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    scripted(
        mock_llm,
        lead=[
            tool_call(
                "team_task_create", reason="拆解任务", outline=["市场概览"], subtasks=[_subtask()]
            ),
            tool_call("spawn_subagent", reason="派发子智能体", subtasks=[_subtask("采集价格")]),
            tool_call(
                "send_subagent_message",
                reason="补充要求",
                subagent_name="research.market_intelligence",
                message="补充竞品价格",
            ),
            tool_call("wait_subagents", reason="等待完成", timeout_ms=100),
            tool_call("finalize_report", reason="收敛交付", outline=["市场概览", "价格带"]),
        ],
        subagent=_child_script(),
    )
    with research_llm(mock_llm), use_task_board(board):
        result = lead_agent.lead_agent_node(_state())
    assert result["report"] == "# 保温杯市场调研报告"
    assert len(board.created) == 2
    assert board.started and board.completed
    assert any(item["role"] == "research.market_intelligence" for item in result["audit_trail"])
    assert result["evidence_pool"][0]["summary"] == "主流价格 69 元"
    assert result["evidence_pool"][0]["key_metrics"] == ["69元"]


def test_lead_updates_working_memory_steps_and_emits_once(research_llm):
    """Lead 把工作步骤写入工作记忆，并在步骤变化时只推送一次快照。"""
    board = _Board()
    steps = [
        LeadTaskStepSchema(id=1, title="采集定价", status="in_progress"),
        LeadTaskStepSchema(id=2, title="核查货源", status="pending"),
    ]
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    scripted(
        mock_llm,
        lead=[
            tool_call(
                "team_task_create",
                reason="拆解任务",
                outline=["市场概览"],
                subtasks=[_subtask()],
                working_steps=steps,
            ),
            tool_call(
                "spawn_subagent",
                reason="派发子智能体",
                subtasks=[_subtask("采集价格")],
                working_steps=steps,
            ),
            tool_call(
                "finalize_report", reason="收敛交付", outline=["市场概览"], working_steps=steps
            ),
        ],
        subagent=_child_script(),
    )
    emitted: list = []
    hooks = RuntimeHooks(working_memory_fn=emitted.append)
    register_hooks("run_working_memory", hooks)
    state = {**_state(), "hook_run_id": "run_working_memory"}
    try:
        with research_llm(mock_llm), use_task_board(board):
            result = lead_agent.lead_agent_node(state)
    finally:
        unregister_hooks("run_working_memory")
    stored = result["working_memory"]["steps"]
    assert [step["id"] for step in stored] == [1, 2]
    assert stored[0]["status"] == "in_progress"
    assert len(emitted) == 1
    assert emitted[0]["goal"] == "调研保温杯"
    assert emitted[0]["steps"] == stored


def test_lead_call_tool_budget_rejects_and_keeps_loop_alive(research_llm):
    """协调员直接工具调用超预算时返回工具错误，再由下一轮收敛交付。"""
    board = _Board()
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    scripted(
        mock_llm,
        lead=[
            tool_call("spawn_subagent", reason="先派子智能体", subtasks=[_subtask()]),
            tool_call("call_tool", reason="尝试直接核验", tool_name="get_current_time"),
            tool_call("finalize_report", reason="收敛交付", outline=["市场概览"]),
        ],
        subagent=_child_script(),
    )
    with research_llm(mock_llm), use_task_board(board):
        result = lead_agent.lead_agent_node(_state())
    call_tool_errors = [
        message for message in result["audit_trail"] if message["agent_type"] == "subagent"
    ]
    assert call_tool_errors
    assert result["report"] == "# 保温杯市场调研报告"


def _alive_team_threads() -> list[threading.Thread]:
    """返回仍存活的 research-team 线程。

    Returns:
        存活线程列表。
    """
    return [
        thread
        for thread in threading.enumerate()
        if thread.name.startswith("research-team") and thread.is_alive()
    ]


def _join_team_threads(timeout: float = 3.0) -> None:
    """等待 research-team 线程退出。

    Args:
        timeout: 最长等待秒数。
    """
    deadline = time.monotonic() + timeout
    for thread in _alive_team_threads():
        thread.join(max(0.0, deadline - time.monotonic()))


def test_lead_node_leaves_no_subagent_threads(research_llm):
    """Lead 节点返回时子智能体线程必须全部退出，不残留 research-team 线程。"""
    board = _Board()
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    scripted(
        mock_llm,
        lead=[
            tool_call("spawn_subagent", reason="派发子智能体", subtasks=[_subtask()]),
            tool_call("finalize_report", reason="收敛交付", outline=["市场概览"]),
        ],
        subagent=_child_script(),
    )
    with research_llm(mock_llm), use_task_board(board):
        result = lead_agent.lead_agent_node(_state())
    _join_team_threads()
    assert result["report"] == "# 保温杯市场调研报告"
    assert board.completed
    assert not _alive_team_threads()


def test_lead_node_cancels_running_subagent_on_close(research_llm, monkeypatch):
    """Lead 节点结束时会取消仍在跑的子智能体，并在有界等待内让其退出。"""
    cancelled: list[str] = []

    def slow_subagent(state, task, cancel_event, messages, parent_context=None):
        """模拟卡在模型调用里的子智能体，只在收到取消信号后退出。"""
        cancel_event.wait(30)
        cancelled.append(task.task_id)
        return {}

    monkeypatch.setattr(lead_board, "_run_subagent", slow_subagent)
    board = _Board()
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    scripted(
        mock_llm,
        lead=[
            tool_call("spawn_subagent", reason="派发子智能体", subtasks=[_subtask()]),
            tool_call("finalize_report", reason="收敛交付", outline=["市场概览"]),
        ],
        subagent=[],
    )
    events: list[str] = []
    hooks = RuntimeHooks(emit_fn=lambda stage, progress: events.append(stage))
    register_hooks("run_close", hooks)
    state = {**_state(), "timeout_seconds": 1.0, "hook_run_id": "run_close"}
    try:
        started = time.monotonic()
        with research_llm(mock_llm), use_task_board(board):
            lead_agent.lead_agent_node(state)
        elapsed = time.monotonic() - started
    finally:
        unregister_hooks("run_close")
        _join_team_threads()
    assert elapsed < 10.0
    assert cancelled
    assert any("取消" in stage for stage in events)
    assert not _alive_team_threads()


def test_interrupt_agent_matches_by_subagent_role_name():
    """interrupt_agent 传角色编号 subagent_name 时必须能命中并取消在跑子智能体。"""
    from concurrent.futures import Future

    events: list[str] = []
    hooks = RuntimeHooks(emit_fn=lambda stage, _pct: events.append(stage))
    board = LeadBoard(state=_state(), budget=ResearchBudget(), hooks=hooks)
    cancel_event = threading.Event()
    board.team_tasks["t1_sub1"] = SubagentTaskSpec(
        task_id="t1_sub1",
        role="research.market_intelligence",
        goal="采集评价",
    )
    board.running["t1_sub1"] = RunningSubagent(
        future=Future(),
        cancel_event=cancel_event,
        messages=[],
    )
    actions = TeamActions(
        board=board,
        state=_state(),
        hooks=hooks,
        budget=ResearchBudget(),
        started_at=0.0,
        keyword="保温杯",
        settings=None,
    )
    reply = actions._interrupt_agent(
        InterruptAgentArguments(reason="跑偏中断", subagent_name="research.market_intelligence")
    )
    assert reply == "已请求中断"
    assert cancel_event.is_set()
    assert any("中断" in stage for stage in events)


def test_coordinator_call_tool_increments_counter_and_emits_single_start(research_llm):
    """连续调用 call_tool 时必须生成唯一证据 ID 且每次只发一次启动事件。"""
    board = _Board()
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 研报"
    scripted(
        mock_llm,
        lead=[
            tool_call("call_tool", reason="核验时间 1", tool_name="get_current_time"),
            tool_call("call_tool", reason="核验时间 2", tool_name="get_current_time"),
            tool_call("finalize_report", reason="完成", outline=["概览"]),
        ],
    )
    events: list[str] = []
    hooks = RuntimeHooks(emit_fn=lambda stage, _pct: events.append(stage))
    register_hooks("run_coord_seq", hooks)
    state = {**_state(), "max_coordinator_tool_calls": 2, "hook_run_id": "run_coord_seq"}
    try:
        with research_llm(mock_llm), use_task_board(board):
            result = lead_agent.lead_agent_node(state)
    finally:
        unregister_hooks("run_coord_seq")
    coord_ev_ids = [ev["evidence_id"] for ev in result["evidence_pool"]]
    assert coord_ev_ids == ["coord_job_team_1", "coord_job_team_2"]
    start_events = [stage for stage in events if "[tool_execution_start]" in stage]
    assert len(start_events) == 2


def test_finalize_absorbs_mid_trajectory_steering_before_synthesizing(monkeypatch):
    """收敛前刚到达的运行期干预应先被吸收并暂缓合成，二次收敛时再带入最终研报。"""
    from taozhi.application.research import lead_actions

    events: list[str] = []
    pending_steering = ["核对结果末尾增加待复核凭证栏目，仅使用已授权文档结果。"]

    def _fetch_steering():
        """首次调用返回待处理干预，后续返回空列表。"""
        items = list(pending_steering)
        pending_steering.clear()
        return items

    hooks = RuntimeHooks(
        emit_fn=lambda stage, _pct: events.append(stage),
        fetch_steering_fn=_fetch_steering,
    )
    state = {
        **_state(),
        "evidence_pool": [
            {"evidence_id": "ev_1", "role": "research.market_intelligence", "status": "ok"}
        ],
    }
    board = LeadBoard(state=state, budget=ResearchBudget(max_turns=4), hooks=hooks)
    synthesized: list[list[str]] = []

    def _fake_synthesizer(_state, work):
        """记录进入终审合成时的干预信箱内容。"""
        synthesized.append(list(work["steering_inbox"]))
        return {"report": "# 研报\n\n## 待复核凭证"}

    monkeypatch.setattr(lead_actions, "run_synthesizer", _fake_synthesizer)
    actions = TeamActions(
        board=board,
        state=state,
        hooks=hooks,
        budget=ResearchBudget(max_turns=4),
        started_at=0.0,
        keyword="保温杯",
        settings=None,
    )
    actions.turn = 2
    first_reply = actions._finalize(FinalizeReportArguments(reason="收敛", outline=["概览"]))
    assert "暂缓收敛" in first_reply
    assert actions.finished is False
    assert synthesized == []
    assert board.work["steering_inbox"] == [
        "核对结果末尾增加待复核凭证栏目，仅使用已授权文档结果。"
    ]
    assert any(stage.startswith("[steering]") for stage in events)

    actions.turn = 3
    second_reply = actions._finalize(
        FinalizeReportArguments(reason="带上干预收敛", outline=["概览"])
    )
    assert second_reply == "已收敛生成研报"
    assert actions.finished is True
    assert synthesized == [["核对结果末尾增加待复核凭证栏目，仅使用已授权文档结果。"]]
