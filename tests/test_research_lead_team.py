"""DSH Agent Teams 风格 Lead 工具循环契约测试（假模型/假 Team 任务板）。"""
from __future__ import annotations

from unittest.mock import MagicMock

from taozhi.application.research import lead_agent
from taozhi.application.research.task_board import use_task_board
from taozhi.application.research.schemas import (
    LeadDecisionSchema,
    LeadSubtaskSchema,
    _SubagentStepSchema,
)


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


def _decision(action: str, **kwargs) -> LeadDecisionSchema:
    """构造 Lead 决策对象。"""
    return LeadDecisionSchema(action=action, thought=f"执行 {action}", **kwargs)


def _state() -> dict:
    """构造 Lead 节点状态。"""
    return {
        "job_id": "job_team", "tenant_id": "tenant_test", "run_version": 1,
        "conversation_id": "conv_team", "hook_run_id": "", "keyword": "保温杯",
        "user_query": "调研保温杯", "steering_inbox": [], "steering_event_ids": [],
        "processed_steering_count": 0, "turn_count": 0, "max_turns": 6,
        "max_parallel_subagents": 2, "max_subagent_steps": 2,
        "max_coordinator_tool_calls": 0, "coordinator_tool_calls": 0,
        "started_at": 0.0, "timeout_seconds": 60.0, "cancelled": False,
        "stop_reason": "continue", "outline": [], "pending_tasks": [],
        "guard_rejections": [], "evidence_pool": [], "invalidated_evidence_ids": [],
        "audit_trail": [], "active_llm_endpoint": "", "llm_route_history": [],
        "artifacts": [], "report": "", "system_status": "RUNNING",
        "long_term_memory": [], "working_memory": {}, "compactions": [], "context_stats": {},
    }


def test_lead_team_tool_loop(research_llm):
    """Lead 通过 Team 工具创建任务、派发/等待/联系子智能体并收敛交付。"""
    board = _Board()
    decisions = [
        _decision("team_task_create", outline=["市场概览"], subtasks=[_subtask()]),
        _decision("spawn_subagent", subtasks=[_subtask("采集价格")]),
        _decision("send_subagent_message",
                  subagent_name="research.market_intelligence", message="补充竞品价格"),
        _decision("wait_subagents", timeout_ms=100),
        _decision("finalize_report", outline=["市场概览", "价格带"]),
    ]
    steps = [
        _SubagentStepSchema(action="call_tool", thought="先检索", tool_name="search_web",
                            query_or_url="保温杯"),
        _SubagentStepSchema(action="finish", thought="证据足够", findings_summary="主流价格 69 元"),
    ]
    mock_llm = MagicMock()

    def fake_chat_json(*, prompt, schema=None, **kwargs):
        """按 schema 分发 Lead 决策与子智能体步骤。"""
        if schema is LeadDecisionSchema:
            return decisions.pop(0)
        if schema is _SubagentStepSchema:
            return steps.pop(0)
        raise AssertionError(f"unexpected schema {schema}")

    mock_llm.chat_json.side_effect = fake_chat_json
    mock_llm.chat.return_value = "# 保温杯市场调研报告"
    with research_llm(mock_llm), use_task_board(board):
        result = lead_agent.lead_agent_node(_state())
    assert result["report"] == "# 保温杯市场调研报告"
    assert len(board.created) == 2
    assert board.started and board.completed
    assert any(item["role"] == "research.market_intelligence"
               for item in result["audit_trail"])
    assert result["evidence_pool"][0]["summary"] == "主流价格 69 元"
    assert not decisions and not steps