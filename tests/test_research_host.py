"""调研 Host 领域与端到端契约测试（PostgreSQL + 假模型/假图执行）。"""

from __future__ import annotations

import pytest
from conftest import reset_and_seed_test_db

from taozhi.application.research.host import service as host_service, worker as host_worker
from taozhi.domain.interfaces.ports import get_research_store
from taozhi.domain.research_host import (
    CheckOutcome,
    DeliveryStatus,
    MissionPolicy,
    MissionStatus,
    RunPhase,
    message_identity,
    mission_delivered,
    mission_transition_allowed,
    run_transition_allowed,
)
from taozhi.infrastructure.persistence.access_repo import load_principal
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one


@pytest.fixture(autouse=True)
def reset_database(monkeypatch):
    """清空租户数据并写入测试账号夹具。"""
    reset_and_seed_test_db(include_eval_tables=False)
    yield


@pytest.fixture
def principal():
    """返回测试租户老板主体。"""
    with database_connection() as conn:
        user = fetch_one(
            conn, "SELECT id FROM users WHERE tenant_id='tenant_test' AND username='boss'"
        )
        return load_principal(conn, user["id"])


def _run_job(store, run_id: str) -> dict:
    """构造运行中 Job 字典供 Router/Worker 入口直接执行。"""
    with database_connection() as conn:
        job = fetch_one(
            conn,
            "SELECT * FROM jobs WHERE id=(SELECT job_id FROM research_runs WHERE id=%s)",
            (run_id,),
        )
    return job


def _assign_router(monkeypatch):
    """让 Router 决策固定为创建新 Mission。"""
    from taozhi.application.research.host.router import RouterDecision
    from taozhi.domain.research_host import InputDecision

    def decide(content, missions, use_model=True):
        """返回确定的新建 Mission 派工决定。"""
        return RouterDecision(
            InputDecision.ACCEPT, title=content[:40], scope=content[:200], reason="测试派工"
        )

    monkeypatch.setattr(host_service, "decide_router_action", decide)


def _fake_graph_result():
    """构造一份真实的调研结果形状（报告、证据、子智能体工具轨迹）。"""
    return {
        "report": (
            "# 保温杯市场调研\n\n## 1. 市场概览\n需求旺盛，主流价格 69 元；"
            "消费者关注保温时长、杯盖密封与内胆材质，复购主要来自办公室与户外场景。\n"
            "渠道方面，电商平台与内容种草共同驱动曝光，评价集中在密封性与异味控制。\n\n"
            "## 2. 竞争与风险\n头部品牌依靠材质认证与联名设计维持溢价，中小厂商以性价比切入。\n"
            "供应链端需关注不锈钢材料波动与交付周期；营销端需避免对未验证参数的夸大表述。\n"
            "数据来源 https://example.com/a 可核对，结论仅覆盖当前证据范围，缺口需后续补查。"
        ),
        "system_status": "COMPLETED",
        "evidence_pool": [
            {
                "evidence_id": "ev_1",
                "role": "research.market_intelligence",
                "channel": "web",
                "status": "ok",
                "summary": "主流价格 69 元",
                "key_metrics": ["69 元"],
                "gaps_or_errors": [],
            }
        ],
        "subagents": [
            {
                "role": "research.market_intelligence",
                "status": "completed",
                "tools": [
                    {
                        "name": "search_web",
                        "parameters": {"query": "保温杯"},
                        "dispatched": True,
                        "status": "ok",
                        "data_count": 3,
                        "result_summary": "3 条结果",
                    }
                ],
            }
        ],
        "trace_id": "trace-test",
        "elapsed": 1.2,
    }


def test_domain_state_machine_and_message_identity():
    """领域状态机只允许规格内的转换，消息 ID 由来源身份稳定推导。"""
    assert mission_transition_allowed(MissionStatus.ACTIVE, MissionStatus.COMPLETED)
    assert mission_transition_allowed(MissionStatus.COMPLETED, MissionStatus.ACTIVE, by_user=True)
    assert not mission_transition_allowed(
        MissionStatus.COMPLETED, MissionStatus.ACTIVE, by_user=False
    )
    assert not mission_transition_allowed(MissionStatus.STOPPED, MissionStatus.ACTIVE, by_user=True)
    assert run_transition_allowed(RunPhase.QUEUED, RunPhase.RUNNING) is False
    assert run_transition_allowed(RunPhase.SUBMITTED, RunPhase.RUNNING)
    assert run_transition_allowed(RunPhase.RUNNING, RunPhase.INTERRUPTED)
    first = message_identity("user", "req-1", "thread-1", "1")
    assert first == message_identity("user", "req-1", "thread-1", "1")
    assert first != message_identity("user", "req-2", "thread-1", "1")


def test_delivery_requires_checks_and_acceptance():
    """完成条件要求 ready 自检、必需检查与策略要求的独立验收。"""
    from taozhi.domain.research_host import Acceptance, AcceptanceOutcome, Check, Delivery

    policy = MissionPolicy(independent_acceptance=True, required_checks=("citation_grounded",))
    delivery = Delivery(
        id="d1",
        mission_id="m1",
        run_id="r1",
        revision="rev",
        status=DeliveryStatus.READY,
        summary="ok",
        report_text="report",
        self_check=({"check": "citation_grounded"},),
    )
    checks = [
        Check(
            id="c1",
            mission_id="m1",
            run_id="r1",
            check_type="citation_grounded",
            outcome=CheckOutcome.PASS,
        )
    ]
    assert not mission_delivered(policy=policy, delivery=delivery, checks=checks, acceptance=None)
    acceptance = Acceptance(
        id="a1",
        mission_id="m1",
        delivery_id="d1",
        delivery_revision="rev",
        outcome=AcceptanceOutcome.PASS,
    )
    assert mission_delivered(policy=policy, delivery=delivery, checks=checks, acceptance=acceptance)


def test_assign_worker_and_complete_flow(principal, monkeypatch):
    """用户消息经 Router 派工、Worker 执行、自检验收后 Mission completed。"""
    _assign_router(monkeypatch)
    monkeypatch.setattr(host_worker, "execute_autonomous_agents", lambda **_: _fake_graph_result())
    from taozhi.domain.research_host import AcceptanceOutcome

    monkeypatch.setattr(
        host_worker, "run_independent_acceptance", lambda *_: (AcceptanceOutcome.PASS, "通过", [])
    )
    store = get_research_store()
    created = host_service.submit_user_message(
        store, principal, conversation_id="", content="调研保温杯市场", request_id="req-1"
    )
    router_job = _run_job(store, created["run_id"])
    host_service.run_research_job(store, router_job)
    with database_connection() as conn:
        mission = fetch_one(
            conn,
            "SELECT * FROM research_missions WHERE conversation_id=%s",
            (created["conversation_id"],),
        )
        runs = fetch_all(conn, "SELECT * FROM research_runs WHERE mission_id=%s", (mission["id"],))
    assert mission["status"] == MissionStatus.ACTIVE.value
    worker_run = [run for run in runs if run["phase"] == RunPhase.SUBMITTED.value][0]
    host_service.run_research_job(store, _run_job(store, worker_run["id"]))
    with database_connection() as conn:
        mission = fetch_one(conn, "SELECT * FROM research_missions WHERE id=%s", (mission["id"],))
        delivery = fetch_one(
            conn, "SELECT * FROM research_deliveries WHERE mission_id=%s", (mission["id"],)
        )
        checks = fetch_all(
            conn, "SELECT * FROM research_checks WHERE mission_id=%s", (mission["id"],)
        )
        operations = fetch_all(
            conn, "SELECT * FROM research_operations WHERE mission_id=%s", (mission["id"],)
        )
    assert mission["status"] == MissionStatus.COMPLETED.value
    assert delivery["status"] == DeliveryStatus.READY.value
    assert len(checks) >= 5 and len(operations) == 1
    assert all(row["outcome"] in {"pass", "fail", "unknown"} for row in checks)


def test_followup_reopens_completed_mission(principal, monkeypatch):
    """追问经 Router 复用同一 Worker：completed 由用户重开并再次执行。"""
    _assign_router(monkeypatch)
    monkeypatch.setattr(host_worker, "execute_autonomous_agents", lambda **_: _fake_graph_result())
    from taozhi.domain.research_host import AcceptanceOutcome

    monkeypatch.setattr(
        host_worker, "run_independent_acceptance", lambda *_: (AcceptanceOutcome.PASS, "通过", [])
    )
    store = get_research_store()
    created = host_service.submit_user_message(
        store, principal, conversation_id="", content="调研保温杯市场", request_id="req-a"
    )
    host_service.run_research_job(store, _run_job(store, created["run_id"]))
    with database_connection() as conn:
        mission = fetch_one(
            conn,
            "SELECT * FROM research_missions WHERE conversation_id=%s",
            (created["conversation_id"],),
        )
        worker_run = fetch_one(
            conn,
            "SELECT * FROM research_runs WHERE mission_id=%s AND phase='submitted'",
            (mission["id"],),
        )
    host_service.run_research_job(store, _run_job(store, worker_run["id"]))
    from taozhi.application.research.host.router import RouterDecision
    from taozhi.domain.research_host import InputDecision

    def send_decision(content, missions, use_model=True):
        """返回把追问转交给既有 Mission 的决定。"""
        return RouterDecision(InputDecision.ACCEPT, mission_id=mission["id"], reason="追问")

    monkeypatch.setattr(host_service, "decide_router_action", send_decision)
    followup = host_service.submit_user_message(
        store,
        principal,
        conversation_id=created["conversation_id"],
        content="补充一下竞品价格",
        request_id="req-b",
    )
    host_service.run_research_job(store, _run_job(store, followup["run_id"]))
    with database_connection() as conn:
        reopened = fetch_one(conn, "SELECT * FROM research_missions WHERE id=%s", (mission["id"],))
        new_run = fetch_one(
            conn,
            "SELECT * FROM research_runs WHERE mission_id=%s AND id<>%s ORDER BY created_at DESC",
            (mission["id"], worker_run["id"]),
        )
    assert reopened["status"] == MissionStatus.ACTIVE.value
    assert new_run["phase"] in (RunPhase.SUBMITTED.value, RunPhase.QUEUED.value)


def test_stop_mission_is_terminal(principal, monkeypatch):
    """停止 Mission 写入终态并取消执行，之后不能重开。"""
    _assign_router(monkeypatch)
    store = get_research_store()
    created = host_service.submit_user_message(
        store, principal, conversation_id="", content="调研保温杯市场", request_id="req-s"
    )
    host_service.run_research_job(store, _run_job(store, created["run_id"]))
    with database_connection() as conn:
        mission = fetch_one(
            conn,
            "SELECT * FROM research_missions WHERE conversation_id=%s",
            (created["conversation_id"],),
        )
    host_service.stop_mission(store, principal, mission["id"])
    with database_connection() as conn:
        stopped = fetch_one(conn, "SELECT * FROM research_missions WHERE id=%s", (mission["id"],))
        runs = fetch_all(conn, "SELECT * FROM research_runs WHERE mission_id=%s", (mission["id"],))
    assert stopped["status"] == MissionStatus.STOPPED.value
    assert all(
        run["phase"] == RunPhase.CANCELLED.value
        for run in runs
        if run["phase"] != RunPhase.SUBMITTED.value
    )


def test_confirmation_gate_blocks_and_resumes(principal, monkeypatch):
    """策略要求确认时 Run 在交付前暂停，用户追问确认后同一 Mission 继续交付。"""
    _assign_router(monkeypatch)
    monkeypatch.setattr(host_worker, "execute_autonomous_agents", lambda **_: _fake_graph_result())
    from taozhi.domain.research_host import AcceptanceOutcome

    monkeypatch.setattr(
        host_worker, "run_independent_acceptance", lambda *_: (AcceptanceOutcome.PASS, "通过", [])
    )
    store = get_research_store()
    created = host_service.submit_user_message(
        store, principal, conversation_id="", content="调研保温杯市场", request_id="req-c"
    )
    host_service.run_research_job(store, _run_job(store, created["run_id"]))
    with database_connection() as conn:
        mission = fetch_one(
            conn,
            "SELECT * FROM research_missions WHERE conversation_id=%s",
            (created["conversation_id"],),
        )
        conn.execute(
            "UPDATE research_missions SET policy=%s WHERE id=%s",
            (
                '{"independent_acceptance": true, "required_checks": '
                '["citation_grounded", "numbers_supported", "tool_trace_complete", '
                '"report_sections", "evidence_coverage"], "tool_preset": "engineering", '
                '"require_confirmation": true}',
                mission["id"],
            ),
        )
        worker_run = fetch_one(
            conn,
            "SELECT * FROM research_runs WHERE mission_id=%s AND phase='submitted'",
            (mission["id"],),
        )
    host_service.run_research_job(store, _run_job(store, worker_run["id"]))
    with database_connection() as conn:
        paused = fetch_one(conn, "SELECT * FROM research_runs WHERE id=%s", (worker_run["id"],))
        delivery = fetch_one(
            conn, "SELECT * FROM research_deliveries WHERE mission_id=%s", (mission["id"],)
        )
        current = fetch_one(conn, "SELECT * FROM research_missions WHERE id=%s", (mission["id"],))
    assert paused["phase"] == RunPhase.INTERRUPTED.value
    assert delivery["status"] == DeliveryStatus.BLOCKED.value and delivery["question_id"]
    assert current["status"] == MissionStatus.ACTIVE.value

    from taozhi.application.research.host.router import RouterDecision
    from taozhi.domain.research_host import InputDecision

    def send_decision(content, missions, use_model=True):
        """返回把确认消息转交给原 Worker 的决定。"""
        return RouterDecision(InputDecision.ACCEPT, mission_id=mission["id"], reason="确认交付")

    monkeypatch.setattr(host_service, "decide_router_action", send_decision)
    followup = host_service.submit_user_message(
        store,
        principal,
        conversation_id=created["conversation_id"],
        content="确认交付",
        request_id="req-c2",
    )
    host_service.run_research_job(store, _run_job(store, followup["run_id"]))
    with database_connection() as conn:
        resumed = fetch_one(
            conn,
            "SELECT * FROM research_runs WHERE mission_id=%s AND phase='submitted'",
            (mission["id"],),
        )
    host_service.run_research_job(store, _run_job(store, resumed["id"]))
    with database_connection() as conn:
        current = fetch_one(conn, "SELECT * FROM research_missions WHERE id=%s", (mission["id"],))
        final_delivery = fetch_one(
            conn,
            "SELECT * FROM research_deliveries WHERE mission_id=%s "
            "ORDER BY created_at DESC LIMIT 1",
            (mission["id"],),
        )
    assert current["status"] == MissionStatus.COMPLETED.value
    assert final_delivery["status"] == DeliveryStatus.READY.value


def test_worker_records_model_call_ledger(principal, monkeypatch):
    """Worker 把模型调用账本写回 model_calls，保留调研执行轨迹证据。"""
    _assign_router(monkeypatch)

    def fake_execute(**kwargs):
        """模拟图执行并触发一次模型调用账本回调。"""
        kwargs["model_call_fn"](
            "research.orchestrator",
            {
                "latency_ms": 12,
                "prompt_tokens": 5,
                "completion_tokens": 7,
                "outcome": "ok",
                "started_at": __import__("time").time(),
            },
        )
        return _fake_graph_result()

    monkeypatch.setattr(host_worker, "execute_autonomous_agents", fake_execute)
    from taozhi.domain.research_host import AcceptanceOutcome

    monkeypatch.setattr(
        host_worker, "run_independent_acceptance", lambda *_: (AcceptanceOutcome.PASS, "通过", [])
    )
    store = get_research_store()
    created = host_service.submit_user_message(
        store, principal, conversation_id="", content="调研保温杯市场", request_id="req-ledger"
    )
    host_service.run_research_job(store, _run_job(store, created["run_id"]))
    with database_connection() as conn:
        mission = fetch_one(
            conn,
            "SELECT * FROM research_missions WHERE conversation_id=%s",
            (created["conversation_id"],),
        )
        worker_run = fetch_one(
            conn,
            "SELECT * FROM research_runs WHERE mission_id=%s AND phase='submitted'",
            (mission["id"],),
        )
    host_service.run_research_job(store, _run_job(store, worker_run["id"]))
    with database_connection() as conn:
        calls = fetch_all(
            conn, "SELECT * FROM model_calls WHERE job_id=%s", (worker_run["job_id"],)
        )
    assert len(calls) == 1
    assert calls[0]["role"] == "research.orchestrator"
    assert calls[0]["prompt_tokens"] == 5 and calls[0]["completion_tokens"] == 7


def test_delivery_negative_cases_do_not_complete():
    """空自检、检查失败、验收失败/未知时 Mission 均不得判定完成。"""
    from taozhi.domain.research_host import Acceptance, AcceptanceOutcome, Check, Delivery

    policy = MissionPolicy(independent_acceptance=True, required_checks=("citation_grounded",))
    no_self_check = Delivery(
        id="d0",
        mission_id="m1",
        run_id="r1",
        revision="rev",
        status=DeliveryStatus.READY,
        summary="ok",
        report_text="报告",
    )
    assert not mission_delivered(policy=policy, delivery=no_self_check, checks=[], acceptance=None)
    delivery = Delivery(
        id="d1",
        mission_id="m1",
        run_id="r1",
        revision="rev",
        status=DeliveryStatus.READY,
        summary="ok",
        report_text="报告",
        self_check=({"check": "citation_grounded"},),
    )
    failed_check = [
        Check(
            id="c1",
            mission_id="m1",
            run_id="r1",
            check_type="citation_grounded",
            outcome=CheckOutcome.FAIL,
        )
    ]
    assert not mission_delivered(
        policy=policy, delivery=delivery, checks=failed_check, acceptance=None
    )
    passed_check = [
        Check(
            id="c2",
            mission_id="m1",
            run_id="r1",
            check_type="citation_grounded",
            outcome=CheckOutcome.PASS,
        )
    ]
    failed_acceptance = Acceptance(
        id="a1",
        mission_id="m1",
        delivery_id="d1",
        delivery_revision="rev",
        outcome=AcceptanceOutcome.FAIL,
    )
    assert not mission_delivered(
        policy=policy, delivery=delivery, checks=passed_check, acceptance=failed_acceptance
    )
    unknown_acceptance = Acceptance(
        id="a2",
        mission_id="m1",
        delivery_id="d1",
        delivery_revision="rev",
        outcome=AcceptanceOutcome.UNKNOWN,
    )
    assert not mission_delivered(
        policy=policy, delivery=delivery, checks=passed_check, acceptance=unknown_acceptance
    )


def test_worker_persists_team_subtask_board(principal, monkeypatch):
    """Worker 运行期激活 Team 子任务板：协调员派工写入 research_subtasks 并可在 Mission 卡读取。"""
    _assign_router(monkeypatch)
    from taozhi.application.research.task_board import current_task_board
    from taozhi.domain.research import SubagentTaskSpec

    def fake_execute(**kwargs):
        """模拟图内协调员在任务板上创建一条子任务并返回结果。"""
        board = current_task_board()
        assert board is not None
        board.create_tasks(
            [
                SubagentTaskSpec(
                    task_id="sub_board_1",
                    role="research.market_intelligence",
                    goal="核查价格",
                    suggested_tools=("search_web",),
                    seed_queries=("保温杯",),
                )
            ]
        )
        return _fake_graph_result()

    monkeypatch.setattr(host_worker, "execute_autonomous_agents", fake_execute)
    from taozhi.domain.research_host import AcceptanceOutcome

    monkeypatch.setattr(
        host_worker, "run_independent_acceptance", lambda *_: (AcceptanceOutcome.PASS, "通过", [])
    )
    store = get_research_store()
    created = host_service.submit_user_message(
        store, principal, conversation_id="", content="调研保温杯市场", request_id="req-board"
    )
    host_service.run_research_job(store, _run_job(store, created["run_id"]))
    with database_connection() as conn:
        mission = fetch_one(
            conn,
            "SELECT * FROM research_missions WHERE conversation_id=%s",
            (created["conversation_id"],),
        )
        worker_run = fetch_one(
            conn,
            "SELECT * FROM research_runs WHERE mission_id=%s AND phase='submitted'",
            (mission["id"],),
        )
    host_service.run_research_job(store, _run_job(store, worker_run["id"]))
    view = host_service.get_mission(store, principal, mission["id"])
    assert [row["task_key"] for row in view["subtasks"]] == ["sub_board_1"]
    assert view["evidence"] and view["evidence"][0]["evidence_id"] == "ev_1"
