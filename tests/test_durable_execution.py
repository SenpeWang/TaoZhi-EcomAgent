"""多智能体两部分编排与持久化步骤工件（Durable Execution）单元测试。"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from taozhi.application.research.lead_actions import specs_from_decision
from taozhi.application.research.orchestration import deserialize_task, serialize_task
from taozhi.application.research.schemas import LeadSubtaskSchema, SpawnSubagentArguments
from taozhi.application.research.strategies import replay_step_artifacts
from taozhi.application.research.subagents import subagent_worker_node
from taozhi.application.research.task_board import TaskBoard, use_task_board
from taozhi.domain.research import (
    ResearchBudget,
    StepArtifact,
    SubagentTaskSpec,
    authorize_subagent_tasks,
    classify_research_scope,
    step_signature,
)


class _InMemoryTaskRepo:
    """内存版调研子任务仓储，用于离线验证步骤工件持久化与跨轮复用。"""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def create_tasks(
        self,
        conn: Any,
        *,
        tenant_id: str,
        job_id: str,
        run_version: int,
        briefs: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """登记子任务行。"""
        created: list[dict[str, Any]] = []
        for idx, brief in enumerate(briefs):
            row = {
                "id": f"row_{len(self.rows) + idx + 1}",
                "tenant_id": tenant_id,
                "job_id": job_id,
                "run_version": run_version,
                "task_key": brief["task_id"],
                "role": brief["role"],
                "status": "ready",
                "brief": dict(brief),
                "result": None,
                "error": "",
            }
            self.rows.append(row)
            created.append(row)
        return created

    def find_task(
        self, conn: Any, *, job_id: str, run_version: int, task_key: str
    ) -> dict[str, Any] | None:
        """按 job_id、run_version 与 task_key 查找任务。"""
        for row in self.rows:
            if (
                row["job_id"] == job_id
                and row["run_version"] == run_version
                and row["task_key"] == task_key
            ):
                return row
        return None

    def claim_task(self, conn: Any, task_id: str, owner_agent: str) -> dict[str, Any] | None:
        """认领任务并置为 running。"""
        for row in self.rows:
            if row["id"] == task_id and row["status"] == "ready":
                row["status"] = "running"
                row["owner_agent"] = owner_agent
                return row
        return None

    def finish_task(
        self,
        conn: Any,
        task_id: str,
        *,
        status: str,
        result: Any = None,
        error: str = "",
    ) -> dict[str, Any] | None:
        """写入任务终态与结构化结果。"""
        for row in self.rows:
            if row["id"] == task_id:
                row["status"] = status
                row["result"] = result
                row["error"] = error
                return row
        return None

    def find_completed_artifact(
        self, conn: Any, *, tenant_id: str, job_id: str, signature: str
    ) -> dict[str, Any] | None:
        """跨 run_version 查找同一任务已完成的最新步骤工件。"""
        matches = [
            row
            for row in self.rows
            if row["tenant_id"] == tenant_id
            and row["job_id"] == job_id
            and row["status"] == "done"
            and isinstance(row.get("result"), dict)
            and isinstance(row["result"].get("step_artifact"), dict)
            and row["result"]["step_artifact"].get("signature") == signature
        ]
        if not matches:
            return None
        matches.sort(key=lambda item: (item["run_version"], item["id"]), reverse=True)
        return dict(matches[0]["result"]["step_artifact"])


class _FakeStore:
    """提供空连接上下文与内存任务仓储的测试存储。"""

    def __init__(self, repo: _InMemoryTaskRepo) -> None:
        self.research_task_repo = repo

    @contextmanager
    def connection(self):
        """返回占位连接对象。"""
        yield object()


def test_step_signature_is_deterministic_and_sensitive_to_contract() -> None:
    """步骤签名对查询顺序与空白不敏感，对目标、压缩简报与工具白名单敏感。"""
    sig_a = step_signature(
        role="research.market_intelligence",
        goal="分析  无线耳机  定价带",
        seed_queries=("无线耳机 价格", "无线耳机 差评"),
        channel_hint="web",
        allowed_tools=("search_web", "fetch_web_page"),
        context_brief="已有结论：主流价格带 99-299 元",
    )
    sig_b = step_signature(
        role="research.market_intelligence",
        goal="分析 无线耳机 定价带",
        seed_queries=("无线耳机 差评", "无线耳机 价格"),
        channel_hint="web",
        allowed_tools=("fetch_web_page", "search_web"),
        context_brief="已有结论：主流价格带 99-299 元",
    )
    sig_different_brief = step_signature(
        role="research.market_intelligence",
        goal="分析 无线耳机 定价带",
        seed_queries=("无线耳机 价格", "无线耳机 差评"),
        channel_hint="web",
        allowed_tools=("search_web", "fetch_web_page"),
        context_brief="补充约束：只看降噪款",
    )
    assert sig_a == sig_b
    assert len(sig_a) == 64
    assert sig_a != sig_different_brief


def test_step_artifact_roundtrip() -> None:
    """StepArtifact 序列化与反序列化保持无损一致。"""
    artifact = StepArtifact(
        signature="abc123",
        task_id="sub_1",
        role="research.sourcing",
        goal="核查 1688 工厂出厂价",
        seed_queries=("降噪耳机 1688",),
        context_brief="重点核查起订量 <= 200 件的工厂",
        evidence={"evidence_id": "sub_1", "role": "research.sourcing", "status": "ok"},
        transition={"task_id": "sub_1", "tools": []},
        metadata={"model_tier": "fast"},
    )
    restored = StepArtifact.from_dict(artifact.to_dict())
    assert restored == artifact


def test_context_brief_flows_through_lead_schema_authorization_and_serialization() -> None:
    """Lead 下发的 context_brief 完整穿透规约生成、领域授权与序列化反序列化。"""
    args = SpawnSubagentArguments(
        reason="首轮派发便携咖啡机差评痛点调研",
        subtasks=[
            LeadSubtaskSchema(
                role="research.market_intelligence",
                goal="调研便携咖啡机差评痛点",
                seed_queries=["便携咖啡机 差评"],
                context_brief="已确认均价 199 元，聚焦漏水与加热慢问题，避免重复查定价",
            )
        ],
    )
    specs = specs_from_decision(args, keyword="便携咖啡机", turn=1)
    assert len(specs) == 1
    assert specs[0].context_brief == "已确认均价 199 元，聚焦漏水与加热慢问题，避免重复查定价"

    scope = classify_research_scope("调研便携咖啡机差评痛点")
    plan = authorize_subagent_tasks(specs, scope, ResearchBudget())
    assert len(plan.tasks) == 1
    assert plan.tasks[0].context_brief == specs[0].context_brief

    restored = deserialize_task(serialize_task(plan.tasks[0]))
    assert restored.context_brief == specs[0].context_brief


def test_subagent_persists_artifact_and_reuses_without_llm_or_tools_on_resume() -> None:
    """首次运行持久化 StepArtifact 并注入 context_brief；重试/跨版本续跑零 LLM 与零工具复用。"""
    repo = _InMemoryTaskRepo()
    store = _FakeStore(repo)
    spec_v1 = SubagentTaskSpec(
        task_id="sub_v1",
        role="research.market_intelligence",
        goal="调研筋膜枪主流价格与痛点",
        seed_queries=("筋膜枪 价格",),
        channel_hint="web",
        context_brief="前序已知：入门款集中在 99-199 元，只需补充续航与噪音差评",
    )
    board_v1 = TaskBoard(store=store, tenant_id="t1", job_id="job_1", run_version=1)
    board_v1.create_tasks([spec_v1])

    captured_prompts: list[str] = []

    class _FakeHarness:
        """用于捕获子智能体渲染提示并返回模拟结论的测试桩。"""

        def __init__(self) -> None:
            self.ledger = MagicMock()
            self.ledger.executions = []
            self.ledger.gaps = []
            self.ledger.counts.return_value = {}

        def run(self, **kwargs: Any) -> SimpleNamespace:
            """记录本次渲染后的提示词并返回确定性正文。"""
            captured_prompts.append(str(kwargs.get("prompt") or ""))
            return SimpleNamespace(content="实测结论：续航衰减与高档位噪音为高频差评。")

    fake_workspace = MagicMock()
    fake_workspace.conversation_id = "conv_1"
    fake_session_factory = MagicMock()
    fake_session_factory.open_agent_workspace.return_value = fake_workspace
    fake_agent_runtime = MagicMock()
    fake_agent_runtime.create_harness.side_effect = lambda: _FakeHarness()
    fake_agent_runtime.create_session.return_value = fake_session_factory

    fake_model_runtime = MagicMock()
    fake_model_runtime.agent_client.return_value.__enter__.return_value = MagicMock()
    fake_mcp = MagicMock()
    fake_mcp.list_tool_specs.return_value = []

    base_state = {
        "user_query": "调研筋膜枪主流价格与痛点",
        "keyword": "筋膜枪",
        "steering_inbox": [],
        "long_term_memory": {},
        "tenant_id": "t1",
        "hook_run_id": "",
        "max_subagent_steps": 2,
    }

    with (
        patch(
            "taozhi.application.research.subagents.get_agent_runtime",
            return_value=fake_agent_runtime,
        ),
        patch(
            "taozhi.application.research.subagents.get_model_runtime",
            return_value=fake_model_runtime,
        ),
        patch("taozhi.application.research.subagents.get_mcp_client", return_value=fake_mcp),
        use_task_board(board_v1),
    ):
        first = subagent_worker_node({**base_state, "current_task": serialize_task(spec_v1)})

    assert len(captured_prompts) == 1
    assert "前序已知：入门款集中在 99-199 元" in captured_prompts[0]
    assert "续航衰减与高档位噪音为高频差评" in first["evidence_pool"][0]["summary"]
    assert repo.rows[0]["status"] == "done"
    assert repo.rows[0]["result"]["reused_from_artifact"] is False
    assert repo.rows[0]["result"]["step_artifact"]["signature"]

    spec_v2 = SubagentTaskSpec(
        task_id="sub_v2",
        role=spec_v1.role,
        goal=spec_v1.goal,
        seed_queries=spec_v1.seed_queries,
        channel_hint=spec_v1.channel_hint,
        context_brief=spec_v1.context_brief,
    )
    board_v2 = TaskBoard(store=store, tenant_id="t1", job_id="job_1", run_version=2)
    board_v2.create_tasks([spec_v2])

    strict_model_runtime = MagicMock()
    strict_model_runtime.agent_client.side_effect = AssertionError("复用工件时不应调用大模型")
    strict_mcp = MagicMock()
    strict_mcp.list_tool_specs.side_effect = AssertionError("复用工件时不应拉取工具")
    strict_mcp.call_tool.side_effect = AssertionError("复用工件时不应调用工具")

    with (
        patch(
            "taozhi.application.research.subagents.get_model_runtime",
            return_value=strict_model_runtime,
        ),
        patch("taozhi.application.research.subagents.get_mcp_client", return_value=strict_mcp),
        use_task_board(board_v2),
    ):
        second = subagent_worker_node({**base_state, "current_task": serialize_task(spec_v2)})

    assert second["evidence_pool"][0]["evidence_id"] == "sub_v2"
    assert second["evidence_pool"][0]["summary"] == first["evidence_pool"][0]["summary"]
    assert "[artifact_reuse:" in second["audit_trail"][0]["decision_reason"]
    assert repo.rows[1]["status"] == "done"
    assert repo.rows[1]["result"]["reused_from_artifact"] is True


def test_replay_step_artifacts_is_deterministic() -> None:
    """相同步骤工件集合多次离线重放生成完全一致的证据载荷、降级报告与 SHA-256。"""
    artifact = StepArtifact(
        signature=step_signature(
            role="research.market_intelligence",
            goal="核查蓝牙音箱定价带",
            seed_queries=("蓝牙音箱 价格",),
        ),
        task_id="sub_replay_1",
        role="research.market_intelligence",
        goal="核查蓝牙音箱定价带",
        seed_queries=("蓝牙音箱 价格",),
        context_brief="聚焦百元级便携款",
        evidence={
            "evidence_id": "sub_replay_1",
            "agent_id": "agent_1",
            "role": "research.market_intelligence",
            "channel": "web",
            "goal": "核查蓝牙音箱定价带",
            "status": "ok",
            "summary": "主流百元便携款集中在 89-169 元。",
            "key_metrics": ["主力价格带: 89-169元"],
            "gaps_or_errors": [],
            "platform_items": {},
            "time_references": ["2026-12-21"],
            "tool_counts": {"search_web": 1},
            "elapsed": 1.2,
        },
        transition={"task_id": "sub_replay_1", "tools": []},
        metadata={"model_tier": "fast"},
    )
    run_from_obj = replay_step_artifacts("蓝牙音箱", [artifact])
    run_from_dict = replay_step_artifacts("蓝牙音箱", [artifact.to_dict()])

    assert run_from_obj == run_from_dict
    assert run_from_obj["artifact_count"] == 1
    assert run_from_obj["signatures"] == [artifact.signature]
    assert "主流百元便携款集中在 89-169 元" in run_from_obj["fallback_report"]
    assert len(run_from_obj["sha256"]) == 64
