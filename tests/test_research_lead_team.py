"""Lead 原生 Team 工具调用循环契约测试（假模型/假 Team 任务板）。"""
from __future__ import annotations

from unittest.mock import MagicMock

from research_support import answer, scripted, tool_call

from taozhi.application.research import lead_agent
from taozhi.application.research.hooks import RuntimeHooks, register_hooks, unregister_hooks
from taozhi.application.research.schemas import LeadSubtaskSchema, LeadTaskStepSchema
from taozhi.application.research.task_board import use_task_board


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


def _subtask(goal: str = "采集保温杯评价") -> LeadSubtaskSchema:
    """构造一个 Team 子任务提案。"""
    return LeadSubtaskSchema(role="research.market_intelligence", goal=goal,
                             suggested_tools=["search_web"], seed_queries=["保温杯"])


def _child_script():
    """构造子智能体的原生工具调用脚本。"""
    return [
        tool_call("search_web", query="保温杯"),
        tool_call("submit_findings", findings_summary="主流价格 69 元", key_metrics=["69元"]),
    ]


def _state() -> dict:
    """构造 Lead 节点状态。"""
    return {
        "job_id": "job_team", "tenant_id": "tenant_test", "run_version": 1,
        "conversation_id": "conv_team", "hook_run_id": "", "keyword": "保温杯",
        "user_query": "调研保温杯", "steering_inbox": [], "steering_event_ids": [],
        "turn_count": 0, "max_turns": 6,
        "max_parallel_subagents": 2, "max_subagent_steps": 2,
        "max_coordinator_tool_calls": 0, "coordinator_tool_calls": 0,
        "started_at": 0.0, "timeout_seconds": 60.0, "cancelled": False,
        "stop_reason": "continue", "outline": [],
        "evidence_pool": [], "invalidated_evidence_ids": [],
        "audit_trail": [], "artifacts": [], "report": "", "system_status": "RUNNING",
        "long_term_memory": [], "working_memory": {}, "compactions": [], "context_stats": {},
    }


def test_lead_team_tool_loop(research_llm):
    """Lead 通过原生 Team 工具创建任务、派发/等待/联系子智能体并收敛交付。"""
    board = _Board()
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    scripted(
        mock_llm,
        lead=[
            tool_call("team_task_create", reason="拆解任务", outline=["市场概览"],
                      subtasks=[_subtask()]),
            tool_call("spawn_subagent", reason="派发子智能体", subtasks=[_subtask("采集价格")]),
            tool_call("send_subagent_message", reason="补充要求",
                      subagent_name="research.market_intelligence", message="补充竞品价格"),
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
    assert any(item["role"] == "research.market_intelligence"
               for item in result["audit_trail"])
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
            tool_call("team_task_create", reason="拆解任务", outline=["市场概览"],
                      subtasks=[_subtask()], working_steps=steps),
            tool_call("spawn_subagent", reason="派发子智能体", subtasks=[_subtask("采集价格")],
                      working_steps=steps),
            tool_call("finalize_report", reason="收敛交付", outline=["市场概览"],
                      working_steps=steps),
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
        message for message in result["audit_trail"]
        if message["agent_type"] == "subagent"
    ]
    assert call_tool_errors
    assert result["report"] == "# 保温杯市场调研报告"