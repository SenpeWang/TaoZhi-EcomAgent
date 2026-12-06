"""调研 Host HTTP 接口契约：消息→Router→Worker→Mission 卡与停止。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from taozhi.application.research.host import service as host_service
from taozhi.application.research.host import worker as host_worker
from taozhi.domain.interfaces.ports import get_research_store
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one
from taozhi.interface.api import app

PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def reset_database():
    """清空租户数据并写入测试账号夹具。"""
    spec = importlib.util.spec_from_file_location("api_setup", PROJECT / "scripts/manage_database.py")
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    with database_connection() as conn:
        conn.execute("TRUNCATE tenants CASCADE")
        conn.execute("TRUNCATE login_attempts")
    setup.seed_test()
    yield


@pytest.fixture
def client():
    """以老板身份登录并返回带 CSRF 头的测试客户端。"""
    c = TestClient(app)
    response = c.post("/api/auth/login", json={"username": "boss", "password": "123456"})
    assert response.status_code == 200, response.text
    c.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return c


def _fake_result() -> dict:
    """返回满足章节/数字检查的最小调研结果。"""
    return {
        "report": (
            "# 保温杯市场调研\n\n## 1. 市场概览\n主流价格 69 元，消费者关注保温时长与密封性。"
            "渠道以电商平台为主，评价集中在异味控制与杯盖耐用性；办公室与户外场景复购较稳定。"
            "内容种草与平台评价共同影响决策，用户更看重材质认证与真实续航表现。\n\n"
            "## 2. 风险\n供应链材料波动需关注，来源 https://example.com/a 可核对。"
            "营销表述需避免夸大未验证参数；结论仅覆盖当前证据范围，缺口需后续补查。"),
        "system_status": "COMPLETED",
        "evidence_pool": [{"evidence_id": "ev_1", "role": "research.market_intelligence",
                           "channel": "web", "status": "ok", "summary": "主流价格 69 元",
                           "key_metrics": ["69 元"], "gaps_or_errors": []}],
        "subagents": [{"role": "research.market_intelligence", "status": "completed",
                       "tools": [{"name": "search_web", "parameters": {"query": "保温杯"},
                                  "dispatched": True, "status": "ok", "data_count": 3,
                                  "result_summary": "3 条结果"}]}],
        "trace_id": "trace-api", "elapsed": 0.8,
    }


def _assign(monkeypatch):
    """把 Router 决策固定为新建 Mission。"""
    from taozhi.application.research.host.router import RouterDecision
    from taozhi.domain.research_host import InputDecision

    def decide(content, missions, use_model=True):
        """返回新建 Mission 的派工决定。"""
        return RouterDecision(InputDecision.ACCEPT, title=content[:40], scope=content[:200])

    monkeypatch.setattr(host_service, "decide_router_action", decide)


def _run_pending(store, run_id: str) -> None:
    """按 Run 找到入队 Job 并同步执行。"""
    with database_connection() as conn:
        run = fetch_one(conn, "SELECT * FROM research_runs WHERE id=%s", (run_id,))
        job = fetch_one(conn, "SELECT * FROM jobs WHERE id=%s", (run["job_id"],))
    host_service.run_research_job(store, job)


def test_research_api_end_to_end(client, monkeypatch):
    """通过新 API 提交调研、同步执行 Router/Worker 并读取 Mission 卡。"""
    _assign(monkeypatch)
    monkeypatch.setattr(host_worker, "execute_autonomous_agents", lambda **_: _fake_result())
    from taozhi.domain.research_host import AcceptanceOutcome
    monkeypatch.setattr(host_worker, "run_independent_acceptance",
                        lambda *_: (AcceptanceOutcome.PASS, "通过", []))
    store = get_research_store()
    submitted = client.post("/api/research/conversations/conv-api/messages",
                            json={"input": "调研保温杯市场", "request_id": "api-req-1"})
    assert submitted.status_code == 202, submitted.text
    payload = submitted.json()
    assert payload["conversation_id"] == "conv-api"
    _run_pending(store, payload["run_id"])
    with database_connection() as conn:
        mission = fetch_one(conn, "SELECT * FROM research_missions WHERE conversation_id='conv-api'")
        worker_run = fetch_one(conn, "SELECT * FROM research_runs WHERE mission_id=%s "
                                     "AND phase='submitted'", (mission["id"],))
    assert mission is not None
    _run_pending(store, worker_run["id"])
    listing = client.get("/api/research/conversations")
    assert listing.status_code == 200
    assert any(item["conversation_id"] == "conv-api" for item in listing.json()["items"])
    detail = client.get(f"/api/research/conversations/conv-api")
    assert detail.status_code == 200 and detail.json()["missions"]
    mission_view = client.get(f"/api/research/missions/{mission['id']}")
    assert mission_view.status_code == 200, mission_view.text
    body = mission_view.json()
    assert body["mission"]["status"] == "completed"
    assert body["delivery"]["status"] == "ready"
    assert body["acceptance"]["outcome"] == "pass"
    assert body["operations"]
    stopped = client.post(f"/api/research/missions/{mission['id']}/stop")
    assert stopped.status_code == 409


def test_message_validation(client):
    """空消息返回 422，不产生任何 Run。"""
    response = client.post("/api/research/conversations/conv-api/messages",
                           json={"input": "", "request_id": "empty"})
    assert response.status_code == 422
    with database_connection() as conn:
        count = fetch_one(conn, "SELECT count(*) AS n FROM research_runs")["n"]
    assert count == 0

def test_submit_message_is_idempotent_and_conflicts_are_409(client):
    """同一 Idempotency-Key 重放复用同一 Run；同 key 不同内容返回 409 且不重复派工。"""
    first = client.post("/api/research/conversations/conv-idem/messages",
                        json={"input": "调研保温杯市场", "request_id": "idem-1"})
    second = client.post("/api/research/conversations/conv-idem/messages",
                         json={"input": "调研保温杯市场", "request_id": "idem-1"})
    assert first.status_code == 202 and second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]
    conflict = client.post("/api/research/conversations/conv-idem/messages",
                           json={"input": "不同的调研问题", "request_id": "idem-1"})
    assert conflict.status_code == 409, conflict.text
    with database_connection() as conn:
        runs = fetch_one(conn, "SELECT count(*) AS n FROM research_runs")["n"]
        messages = fetch_one(conn, "SELECT count(*) AS n FROM research_messages")["n"]
        jobs = fetch_one(conn, "SELECT count(*) AS n FROM jobs WHERE kind='research'")["n"]
    assert (runs, messages, jobs) == (1, 1, 1)

def test_legacy_mission_is_redacted_when_sources_invalid(client):
    """旧 job 来源失效时，会话列表/详情隐藏标题、诉求与报告，防旁路泄露。"""
    from taozhi.domain.access import RESTRICTED_QUESTION
    from taozhi.infrastructure.persistence import job_repo
    from taozhi.infrastructure.persistence.access_repo import load_principal

    store = get_research_store()
    with database_connection() as conn:
        user = fetch_one(conn, "SELECT id FROM users WHERE tenant_id='tenant_test' "
                               "AND username='boss'")
        principal = load_principal(conn, user["id"])
        job = job_repo.create_job(conn, principal, "research", principal.root, {},
                                  question="公开主题", level=1, key="legacy-redact")
        conn.execute("UPDATE jobs SET state='completed', sources=%s WHERE id=%s",
                     ('[{"document_id":"已撤权"}]', job["id"]))
        store.research_host.create_thread(
            conn, thread_id="rthread_legacy", kind="router", tenant_id="tenant_test",
            user_id=principal.id, conversation_id="conv_legacy", mission_id=None,
            title="历史会话")
        store.research_host.create_mission(
            conn, mission_id="mission_legacy", router_thread_id="rthread_legacy",
            conversation_id="conv_legacy", tenant_id="tenant_test", owner_id=principal.id,
            title="公开主题", original_request="公开主题的原始诉求",
            authorization={"legacy_job_id": job["id"]},
            policy={"independent_acceptance": False, "required_checks": []})
        store.research_host.create_thread(
            conn, thread_id="wthread_legacy", kind="worker", tenant_id="tenant_test",
            user_id=principal.id, conversation_id="conv_legacy",
            mission_id="mission_legacy", title="公开主题")
        store.research_host.create_run(
            conn, run_id="run_legacy", thread_id="wthread_legacy",
            mission_id="mission_legacy", request={})
        store.research_host.insert_delivery(
            conn, id="delivery_legacy", mission_id="mission_legacy", run_id="run_legacy",
            revision="rev", status="ready", summary="保密洞察",
            report_text="保密洞察全文", report_sha256="x", self_check=[{"check": "ok"}])
    listing = client.get("/api/research/conversations")
    assert listing.status_code == 200
    assert "公开主题" not in listing.text
    assert RESTRICTED_QUESTION in listing.text
    detail = client.get("/api/research/conversations/conv_legacy")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["missions"][0]["title"] == RESTRICTED_QUESTION
    assert "保密洞察" not in detail.text and "公开主题的原始诉求" not in detail.text
    assert body["missions_view"][0]["delivery"] is None
