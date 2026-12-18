"""验证评测中心 AGENT/RAG 双体系、不可变技术栈与 Prompt 留痕及窄写宽读权限。"""

from __future__ import annotations

from datetime import datetime, timezone

from conftest import reset_and_seed_test_db
from fastapi.testclient import TestClient

from taozhi.infrastructure.persistence.database import database_connection, fetch_all
from taozhi.infrastructure.persistence.eval_run_repo import insert_report
from taozhi.interface.api import app


def _login(username: str) -> TestClient:
    """以指定账号登录并返回带会话的测试客户端。

    Args:
        username: 登录用户名。
    """
    client = TestClient(app)
    resp = client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200, resp.text
    client.headers["X-CSRF-Token"] = resp.json()["csrf_token"]
    return client


def test_evaluation_center_wide_read_narrow_write_and_immutable_profiles(monkeypatch) -> None:
    """验证评测中心宽读窄写：员工只读，配置写入幂等且历史版本不可变。

    Args:
        monkeypatch: pytest 提供的补丁夹具，用于替换属性或环境变量。
    """
    from taozhi.config import load_config

    assert load_config().mode == "test" and load_config().dsn.endswith("/ecom_test")
    reset_and_seed_test_db()

    admin = _login("admin")
    staff = _login("staff")
    leader = _login("leader")

    profile_payload = {
        "eval_kind": "agent",
        "version_tag": "v1-agent-baseline",
        "tech_stack": {"model": "sensenova-6.9-flash", "orchestration": "langgraph"},
        "retrieval_params": {"max_turns": 5},
        "prompt_snapshots": {"orchestrator": "strict supervisor prompt v1"},
        "notes": "V1 基准配置",
    }
    assert staff.post("/api/evaluations/profiles", json=profile_payload).status_code == 403
    assert leader.post("/api/evaluations/profiles", json=profile_payload).status_code == 403

    created = admin.post("/api/evaluations/profiles", json=profile_payload)
    assert created.status_code == 201, created.text
    created_data = created.json()
    assert created_data["created_by_name"] == "系统管理员"
    assert created_data["created_by_username"] == "admin"
    profile_id = created_data["profile_id"]
    again = admin.post("/api/evaluations/profiles", json=profile_payload)
    assert again.status_code == 201 and again.json()["profile_id"] == profile_id
    conflict = admin.post(
        "/api/evaluations/profiles",
        json={**profile_payload, "tech_stack": {"model": "another-model"}},
    )
    assert conflict.status_code == 409

    with database_connection() as conn:
        owner = fetch_all(conn, "SELECT id, tenant_id FROM users WHERE username='admin'")[0]
        insert_report(
            conn,
            owner["tenant_id"],
            owner["id"],
            {
                "run_id": "run_agent_v1_001",
                "created_at": datetime(2026, 11, 23, 4, 0, tzinfo=timezone.utc),
                "mode": "live",
                "eval_kind": "agent",
                "profile_id": profile_id,
                "git_sha": "abc1234",
                "dataset_sha256": "d" * 64,
                "judges_sha256": "j" * 64,
                "report_sha256": "r" * 64,
                "baseline_sha256": None,
                "dataset_id": "v1_20261123_agent",
                "dataset_name": "V1 Agent 调研基准集",
                "dataset_version": "v1_20261123",
                "dataset_suite": "agent_research",
                "dataset_description": "V1 Agent 合成基准",
                "cases": [{"id": "AGENT-MOQ-011", "question": "比价测试"}],
                "schema_version": 1,
                "pass_rate": 1.0,
                "mean_score": 1.0,
                "latency_p50_ms": 120,
                "latency_p95_ms": 240,
                "total_tokens": 500,
                "judges": [],
                "metrics": {"provenance": {}},
                "gate_passed": True,
                "passed_cases": 1,
                "failed_cases": 0,
                "unassessable_cases": 0,
            },
            [
                {
                    "case_id": "AGENT-MOQ-011",
                    "case_sha256": "c" * 64,
                    "name": "MOQ 阶梯价",
                    "category": "sourcing",
                    "suite": "standard",
                    "status": "passed",
                    "score": 1.0,
                    "hard_failure": False,
                    "trace_id": None,
                    "expected": ["search_1688"],
                    "observed": [],
                    "steps_complete": True,
                    "verdicts": [],
                }
            ],
        )

    assert staff.get("/api/evaluations/datasets?eval_kind=agent").status_code == 200
    detail = staff.get("/api/evaluations/datasets/v1_20261123_agent")
    assert detail.status_code == 200
    assert detail.json()["cases"][0]["id"] == "AGENT-MOQ-011"

    staff_profiles = staff.get("/api/evaluations/profiles?eval_kind=agent")
    assert staff_profiles.status_code == 200
    assert staff_profiles.json()["items"][0]["version_tag"] == "v1-agent-baseline"

    admin_profiles = admin.get("/api/evaluations/profiles?eval_kind=agent")
    assert admin_profiles.status_code == 200
    assert admin_profiles.json()["items"][0]["batch_count"] == 1
    assert admin_profiles.json()["items"][0]["avg_pass_rate"] == 1.0
    assert admin_profiles.json()["items"][0]["created_by_name"] == "系统管理员"
    assert admin_profiles.json()["items"][0]["created_by_username"] == "admin"

    assert admin.get("/api/evaluations/runs?eval_kind=rag").json()["items"] == []
    runs_resp = admin.get(
        "/api/evaluations/runs?eval_kind=agent&dataset_id=v1_20261123_agent"
    ).json()
    assert len(runs_resp["items"]) == 1
    assert runs_resp["items"][0]["owner_name"] == "系统管理员"
    assert runs_resp["items"][0]["owner_username"] == "admin"

    baseline_resp = admin.post(
        "/api/evaluations/baselines",
        json={"run_id": "run_agent_v1_001", "note": "基线校验"},
    )
    assert baseline_resp.status_code == 201, baseline_resp.text
    assert baseline_resp.json()["created_by_name"] == "系统管理员"
    assert baseline_resp.json()["created_by_username"] == "admin"
    baselines_list = staff.get("/api/evaluations/baselines?eval_kind=agent").json()["items"]
    assert baselines_list[0]["created_by_name"] == "系统管理员"
    assert baselines_list[0]["created_by_username"] == "admin"

    trigger_body = {
        "eval_kind": "agent",
        "dataset_id": "v1_20261123_agent",
        "profile_id": profile_id,
        "note": "复测 V1",
    }
    assert staff.post("/api/evaluations/runs/trigger", json=trigger_body).status_code == 403
    trig = admin.post("/api/evaluations/runs/trigger", json=trigger_body)
    assert trig.status_code == 202, trig.text

    audit_items = admin.get("/api/evaluations/audit-logs").json()["items"]
    assert audit_items[0]["actor_name"] == "系统管理员"
    assert audit_items[0]["actor_username"] == "admin"

    with database_connection() as conn:
        audits = fetch_all(conn, "SELECT action, actor_id FROM eval_audit_logs ORDER BY created_at")
    assert [a["action"] for a in audits] == ["register_profile", "set_baseline", "trigger_run"]
