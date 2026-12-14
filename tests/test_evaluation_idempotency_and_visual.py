"""评测中心幂等性、用例存储解耦、生命周期状态机与可视化接口集成测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from conftest import reset_and_seed_test_db
from fastapi.testclient import TestClient

from taozhi.application.evaluation import dataset_snapshots as snapshots
from taozhi.domain import evaluation_metrics
from taozhi.infrastructure.persistence import eval_dataset_repo, eval_run_repo
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one
from taozhi.interface.api import app

ROOT = Path(__file__).resolve().parents[1]


def _setup_test_db() -> None:
    """清空并重建测试租户与基础账号夹具。"""
    reset_and_seed_test_db()


@pytest.fixture()
def seeded_db():
    """在每个测试前后清理并重置评测中心数据。"""
    _setup_test_db()
    yield
    with database_connection() as conn:
        conn.execute(
            "TRUNCATE eval_audit_logs, eval_baselines, eval_run_reports, eval_case_results, "
            "eval_runs, eval_dataset_snapshot_cases, eval_dataset_snapshots, "
            "eval_dataset_cases, eval_datasets, eval_profiles, jobs, tenants CASCADE"
        )
        conn.execute("TRUNCATE login_attempts")


def _login(username: str) -> TestClient:
    """登录指定账号并返回携带 CSRF 头的测试客户端。"""
    client = TestClient(app)
    resp = client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200, resp.text
    client.headers["X-CSRF-Token"] = resp.json()["csrf_token"]
    return client


def _user_info(username: str) -> dict:
    """读取指定测试账号的主键与租户编号。"""
    with database_connection() as conn:
        return fetch_one(conn, "SELECT id, tenant_id FROM users WHERE username=%s", (username,))


def test_alembic_002_reversibility() -> None:
    """验证 002 迁移支持 upgrade head -> downgrade 001_baseline -> upgrade head。"""
    cfg = AlembicConfig(str(ROOT / "alembic.ini"))
    alembic_command.upgrade(cfg, "head")
    alembic_command.downgrade(cfg, "001_baseline")
    with database_connection() as conn:
        table_row = fetch_one(conn, "SELECT to_regclass('public.eval_dataset_cases') AS tbl")
        assert table_row["tbl"] is None
        col_row = fetch_one(
            conn,
            "SELECT 1 AS hit FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='eval_datasets' AND column_name='status'",
        )
        assert col_row is None
    alembic_command.upgrade(cfg, "head")
    with database_connection() as conn:
        for table_name in ("eval_dataset_cases",):
            assert (
                fetch_one(conn, "SELECT to_regclass(%s) AS tbl", (f"public.{table_name}",))["tbl"]
                is not None
            )
        for table_name, col_name in (
            ("eval_datasets", "status"),
            ("eval_datasets", "source_corpus_sha256"),
            ("eval_dataset_snapshot_cases", "canonical_case_id"),
            ("eval_case_results", "metric_scores"),
            ("eval_runs", "metric_schema_version"),
        ):
            hit = fetch_one(
                conn,
                "SELECT 1 AS hit FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s AND column_name=%s",
                (table_name, col_name),
            )
            assert hit is not None, f"missing {table_name}.{col_name}"


def test_alembic_003_reversibility_and_backfill() -> None:
    """验证 003 迁移可逆性、Python 规范化 sha256 回填及降级无损恢复 cases_payload。"""
    cfg = AlembicConfig(str(ROOT / "alembic.ini"))
    alembic_command.upgrade(cfg, "head")
    alembic_command.downgrade(cfg, "002_eval_idempotency_and_visual_model")
    rag_case = {
        "case_id": "MIG-RAG-1",
        "canonical_case_id": "CANON-MIG-1",
        "capability": "retrieval",
        "category": "exact",
        "qtype": "fact",
        "difficulty": "easy",
        "track": "golden",
        "question": "问题一",
    }
    agent_case = {
        "id": "MIG-AGENT-1",
        "capability": "sourcing",
        "track": "benchmark",
        "prompt": "提示一",
    }
    with database_connection() as conn:
        for col_name in ("archived", "cases_payload"):
            hit = fetch_one(
                conn,
                "SELECT 1 AS hit FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='eval_datasets' AND column_name=%s",
                (col_name,),
            )
            assert hit is not None, f"downgrade 后缺少 {col_name}"
        conn.execute("TRUNCATE eval_dataset_cases, eval_datasets CASCADE")
        rag_payload = json.dumps([rag_case], ensure_ascii=False)
        agent_payload = json.dumps([agent_case], ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO eval_datasets(dataset_id, name, eval_kind, version, source, suite,
                                      archived, status, content_sha256, case_count,
                                      cases_payload, metadata, schema_version)
            VALUES
                ('ds_mig_rag', 'rag_core', 'rag', 'v_mig', 'live', 'rag_core',
                 true, 'frozen', '1', 1, %s::jsonb, '{}'::jsonb, 1),
                ('ds_mig_agent', 'agent_research', 'agent', 'v_mig', 'live', 'agent_research',
                 false, 'frozen', '2', 1, %s::jsonb, '{}'::jsonb, 1)
            """,
            (rag_payload, agent_payload),
        )
    alembic_command.upgrade(cfg, "head")
    with database_connection() as conn:
        for col_name in ("archived", "cases_payload"):
            hit = fetch_one(
                conn,
                "SELECT 1 AS hit FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name='eval_datasets' AND column_name=%s",
                (col_name,),
            )
            assert hit is None, f"upgrade 后仍残留 {col_name}"
        rag_ds = fetch_one(conn, "SELECT status FROM eval_datasets WHERE dataset_id='ds_mig_rag'")
        assert rag_ds["status"] == "archived"
        rag_cases = eval_dataset_repo.dataset_cases(conn, "ds_mig_rag")
        assert len(rag_cases) == 1
        assert rag_cases[0]["case_id"] == "MIG-RAG-1"
        assert rag_cases[0]["canonical_case_id"] == "CANON-MIG-1"
        assert rag_cases[0]["case_sha256"] == snapshots.case_sha256(rag_case)
        assert rag_cases[0]["capability"] == "retrieval"
        assert rag_cases[0]["category"] == "exact"
        assert rag_cases[0]["qtype"] == "fact"
        assert rag_cases[0]["difficulty"] == "easy"
        assert rag_cases[0]["track"] == "golden"
        assert rag_cases[0]["ordinal"] == 0
        agent_cases = eval_dataset_repo.dataset_cases(conn, "ds_mig_agent")
        assert len(agent_cases) == 1
        assert agent_cases[0]["case_id"] == "MIG-AGENT-1"
        assert agent_cases[0]["canonical_case_id"] == "MIG-AGENT-1"
        assert agent_cases[0]["case_sha256"] == snapshots.case_sha256(agent_case)
        assert agent_cases[0]["capability"] == "sourcing"
        assert agent_cases[0]["track"] == "benchmark"
    alembic_command.downgrade(cfg, "002_eval_idempotency_and_visual_model")
    with database_connection() as conn:
        rag_restored = fetch_one(
            conn, "SELECT archived, cases_payload FROM eval_datasets WHERE dataset_id='ds_mig_rag'"
        )
        assert rag_restored["archived"] is True
        assert rag_restored["cases_payload"] == [rag_case]
        agent_restored = fetch_one(
            conn,
            "SELECT archived, cases_payload FROM eval_datasets WHERE dataset_id='ds_mig_agent'",
        )
        assert agent_restored["archived"] is False
        assert agent_restored["cases_payload"] == [agent_case]
    alembic_command.upgrade(cfg, "head")
    with database_connection() as conn:
        conn.execute("TRUNCATE eval_dataset_cases, eval_datasets CASCADE")


def test_alembic_004_reversibility() -> None:
    """验证 004 迁移可逆性：清理 legacy_archive、迁移历史状态并收紧约束。"""
    cfg = AlembicConfig(str(ROOT / "alembic.ini"))
    alembic_command.upgrade(cfg, "head")
    alembic_command.downgrade(cfg, "003_drop_eval_legacy_compat_columns")
    reset_and_seed_test_db()
    admin = _user_info("admin")
    with database_connection() as conn:
        assert (
            fetch_one(conn, "SELECT to_regclass('public.legacy_archive') AS tbl")["tbl"] is not None
        )
        node = fetch_one(
            conn, "SELECT id FROM org_nodes WHERE tenant_id=%s LIMIT 1", (admin["tenant_id"],)
        )
        conn.execute(
            "INSERT INTO jobs(id, tenant_id, owner_id, owner_version, node_id, kind, question, state, fingerprint) "
            "VALUES('job_mig_004', %s, %s, 1, %s, 'ask', 'q', 'legacy', 'fp_mig_004')",
            (admin["tenant_id"], admin["id"], node["id"]),
        )
        conn.execute(
            "INSERT INTO eval_datasets(dataset_id, name, eval_kind, version, source, suite, "
            "status, content_sha256, case_count, metadata, schema_version) "
            "VALUES('ds_mig_004', 'agent_research', 'agent', 'v_mig_004', 'synthetic_trace_regrade', "
            "'agent_research', 'frozen', '3', 0, '{}'::jsonb, 1)"
        )
        for suffix, mode, rsha in (
            ("live", "live", "sha_live_004"),
            ("syn", "synthetic_trace_regrade", "sha_syn_004"),
        ):
            conn.execute(
                "INSERT INTO eval_runs(tenant_id, run_id, owner_id, created_at, mode, dataset_sha256, "
                "judges_sha256, report_sha256, metrics, gate_passed, passed_cases, failed_cases, "
                "unassessable_cases, dataset_id, eval_kind, scope, dataset_version, run_seq) "
                "VALUES(%s, %s, %s, now(), %s, 'dsha', 'jsha', %s, '{}'::jsonb, true, 1, 0, 0, "
                "'ds_mig_004', 'agent', 'full', 'v_mig_004', 1)",
                (admin["tenant_id"], f"run_mig_{suffix}", admin["id"], mode, rsha),
            )
            conn.execute(
                "INSERT INTO eval_baselines(baseline_id, tenant_id, eval_kind, dataset_id, dataset_version, "
                "scope, mode, run_id, created_by, active) "
                "VALUES(%s, %s, 'agent', 'ds_mig_004', 'v_mig_004', 'full', %s, %s, %s, true)",
                (f"bl_mig_{suffix}", admin["tenant_id"], mode, f"run_mig_{suffix}", admin["id"]),
            )
    alembic_command.upgrade(cfg, "head")
    alembic_command.upgrade(cfg, "head")
    with database_connection() as conn:
        assert fetch_one(conn, "SELECT to_regclass('public.legacy_archive') AS tbl")["tbl"] is None
        job = fetch_one(conn, "SELECT state FROM jobs WHERE id='job_mig_004'")
        assert job["state"] == "cancelled"
        ds = fetch_one(conn, "SELECT source FROM eval_datasets WHERE dataset_id='ds_mig_004'")
        assert ds["source"] == "live"
        syn_run = fetch_one(conn, "SELECT mode, run_seq FROM eval_runs WHERE run_id='run_mig_syn'")
        assert syn_run["mode"] == "live" and syn_run["run_seq"] == 2
        bl_live = fetch_one(
            conn, "SELECT mode, active FROM eval_baselines WHERE baseline_id='bl_mig_live'"
        )
        bl_syn = fetch_one(
            conn, "SELECT mode, active FROM eval_baselines WHERE baseline_id='bl_mig_syn'"
        )
        assert bl_live["mode"] == "live" and bl_live["active"] is True
        assert bl_syn["mode"] == "live" and bl_syn["active"] is False
        for sql, params in (
            (
                "INSERT INTO jobs(id, tenant_id, owner_id, owner_version, node_id, kind, question, state, fingerprint) "
                "VALUES('job_mig_004_bad', %s, %s, 1, %s, 'ask', 'q', 'legacy', 'fp_bad')",
                (admin["tenant_id"], admin["id"], node["id"]),
            ),
            (
                "INSERT INTO eval_audit_logs(audit_id, tenant_id, actor_id, action, target_id) "
                "VALUES('aud_bad', %s, %s, 'migrate_dataset_versions', 'ds_mig_004')",
                (admin["tenant_id"], admin["id"]),
            ),
            (
                "INSERT INTO eval_datasets(dataset_id, name, eval_kind, version, source, suite, "
                "status, content_sha256, case_count, metadata, schema_version) "
                "VALUES('ds_bad_src', 'agent_research', 'agent', 'v_bad', 'synthetic_trace_regrade', "
                "'agent_research', 'frozen', '4', 0, '{}'::jsonb, 1)",
                (),
            ),
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute(sql, params)
    alembic_command.downgrade(cfg, "003_drop_eval_legacy_compat_columns")
    with database_connection() as conn:
        assert (
            fetch_one(conn, "SELECT to_regclass('public.legacy_archive') AS tbl")["tbl"] is not None
        )
    alembic_command.upgrade(cfg, "head")
    with database_connection() as conn:
        conn.execute("TRUNCATE eval_dataset_cases, eval_datasets, jobs, tenants CASCADE")


def test_trigger_idempotency_key_and_conflict(seeded_db) -> None:
    """验证触发评测的 Idempotency-Key 重放、并发排队不冲突与参数冲突拒绝。"""
    with database_connection() as conn:
        eval_dataset_repo.upsert_dataset(
            conn,
            {
                "dataset_id": "ds_idem_v1",
                "name": "agent_research",
                "eval_kind": "agent",
                "version": "v1_idem",
                "source": "live",
                "suite": "agent_research",
                "status": "frozen",
                "content_sha256": "1" * 64,
                "case_count": 1,
                "cases": [{"id": "CASE-1", "question": "q1", "execution_mode": "live"}],
                "metadata": {"modes": ["live"], "scopes": ["full"]},
            },
        )

    admin = _login("admin")
    payload = {
        "eval_kind": "agent",
        "dataset_id": "ds_idem_v1",
        "scope": "full",
        "mode": "live",
        "note": "first trigger",
    }
    first = admin.post(
        "/api/evaluations/runs/trigger",
        json=payload,
        headers={"Idempotency-Key": "trig-key-001"},
    )
    assert first.status_code == 202, first.text
    first_data = first.json()
    assert first_data["replayed"] is False

    replay = admin.post(
        "/api/evaluations/runs/trigger",
        json=payload,
        headers={"Idempotency-Key": "trig-key-001"},
    )
    assert replay.status_code == 202, replay.text
    replay_data = replay.json()
    assert replay_data["replayed"] is True
    assert replay_data["job_id"] == first_data["job_id"]

    conflict = admin.post(
        "/api/evaluations/runs/trigger",
        json={**payload, "note": "modified note"},
        headers={"Idempotency-Key": "trig-key-001"},
    )
    assert conflict.status_code == 409

    blank_header_replay = admin.post(
        "/api/evaluations/runs/trigger",
        json={**payload, "idempotency_key": "trig-key-001"},
        headers={"Idempotency-Key": "   "},
    )
    assert blank_header_replay.status_code == 202, blank_header_replay.text
    assert blank_header_replay.json()["replayed"] is True
    assert blank_header_replay.json()["job_id"] == first_data["job_id"]

    with database_connection() as conn:
        jobs = fetch_all(conn, "SELECT id, payload FROM jobs WHERE kind='evaluation'")
        assert len(jobs) == 1
        assert jobs[0]["payload"]["run_seq"] == 1


def test_insert_report_sha256_idempotency(seeded_db) -> None:
    """验证同 report_sha256 不同 run_id 时幂等复用原 run_id，跨发起人拒绝。"""
    admin = _user_info("admin")
    staff = _user_info("staff")
    report_sha = "a" * 64
    base_report = {
        "run_id": "run_sha_orig",
        "created_at": datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        "mode": "live",
        "eval_kind": "agent",
        "git_sha": "sha1",
        "dataset_sha256": "d" * 64,
        "judges_sha256": "j" * 64,
        "report_sha256": report_sha,
        "baseline_sha256": None,
        "dataset_id": "ds_sha_v1",
        "dataset_name": "agent_research",
        "dataset_version": "v1_sha",
        "dataset_suite": "agent_research",
        "cases": [{"id": "C1", "question": "q"}],
        "schema_version": 1,
        "metric_schema_version": evaluation_metrics.SCHEMA_VERSION,
        "pass_rate": 1.0,
        "mean_score": 1.0,
        "latency_p50_ms": 100,
        "latency_p95_ms": 200,
        "total_tokens": 300,
        "judges": [],
        "metrics": {"provenance": {}},
        "gate_passed": True,
        "passed_cases": 1,
        "failed_cases": 0,
        "unassessable_cases": 0,
    }
    case_rows = [
        {
            "case_id": "C1",
            "case_sha256": "c" * 64,
            "name": "C1",
            "category": "sourcing",
            "suite": "agent_research",
            "status": "passed",
            "score": 1.0,
            "hard_failure": False,
            "trace_id": None,
            "expected": [],
            "observed": [],
            "steps_complete": True,
            "verdicts": [],
        }
    ]

    with database_connection() as conn:
        created = eval_run_repo.insert_report(
            conn, admin["tenant_id"], admin["id"], dict(base_report), case_rows
        )
        assert created is True

        retry_report = {**base_report, "run_id": "run_sha_different_id"}
        recreated = eval_run_repo.insert_report(
            conn, admin["tenant_id"], admin["id"], retry_report, case_rows
        )
        assert recreated is False
        assert retry_report["run_id"] == "run_sha_orig"

        with pytest.raises(ValueError, match="其他发起人"):
            eval_run_repo.insert_report(
                conn,
                staff["tenant_id"],
                staff["id"],
                {**base_report, "run_id": "run_sha_other_owner"},
                case_rows,
            )


def test_dataset_cases_decoupling_and_snapshot_reuse(seeded_db) -> None:
    """验证 eval_dataset_cases 独立读写与快照幂等复用。"""
    admin_info = _user_info("admin")
    cases = [
        {
            "case_id": "RAG-101",
            "canonical_case_id": "CANON-101",
            "capability": "retrieval",
            "category": "exact",
            "qtype": "fact",
            "difficulty": "easy",
            "track": "golden",
            "question": "问题一",
        },
        {
            "case_id": "RAG-102",
            "canonical_case_id": "CANON-102",
            "capability": "reasoning",
            "category": "compare",
            "qtype": "compare",
            "difficulty": "hard",
            "track": "capability",
            "question": "问题二",
        },
    ]
    with database_connection() as conn:
        eval_dataset_repo.upsert_dataset(
            conn,
            {
                "dataset_id": "ds_decoupled_v1",
                "name": "rag_core",
                "eval_kind": "rag",
                "version": "v1_decoupled",
                "source": "live",
                "suite": "rag_core",
                "status": "frozen",
                "source_corpus_sha256": "f" * 64,
                "content_sha256": "e" * 64,
                "case_count": 2,
                "metadata": {"modes": ["live"], "scopes": ["full"]},
            },
        )
        inserted_count = eval_dataset_repo.replace_dataset_cases(
            conn, "ds_decoupled_v1", "rag_core", cases
        )
        assert inserted_count == 2

        snap1 = snapshots.ensure_snapshot(
            eval_dataset_repo,
            conn,
            admin_info["tenant_id"],
            "rag",
            "v1_decoupled",
            "ds_decoupled_v1",
            admin_info["id"],
        )
        snap2 = snapshots.ensure_snapshot(
            eval_dataset_repo,
            conn,
            admin_info["tenant_id"],
            "rag",
            "v1_decoupled",
            "ds_decoupled_v1",
            admin_info["id"],
        )
        assert snap1["snapshot_id"] == snap2["snapshot_id"]
        assert snap1["case_count"] == 2

        snap_cases = eval_dataset_repo.dataset_snapshot_cases(
            conn, admin_info["tenant_id"], snap1["snapshot_id"]
        )
        assert [c["canonical_case_id"] for c in snap_cases] == ["CANON-101", "CANON-102"]
        assert snap_cases[0]["capability"] == "retrieval"
        assert snap_cases[1]["difficulty"] == "hard"

    client = _login("staff")
    ds_list = client.get("/api/evaluations/datasets", params={"source_corpus_sha256": "f" * 64})
    assert ds_list.status_code == 200
    assert [d["dataset_id"] for d in ds_list.json()["items"]] == ["ds_decoupled_v1"]

    detail = client.get("/api/evaluations/datasets/ds_decoupled_v1")
    assert detail.status_code == 200
    assert [c["case_id"] for c in detail.json()["cases"]] == ["RAG-101", "RAG-102"]

    raw = client.get("/api/evaluations/datasets/ds_decoupled_v1/raw")
    assert raw.status_code == 200
    assert len(raw.json()["cases"]) == 2


def test_dataset_lifecycle_state_machine(seeded_db) -> None:
    """验证草稿/冻结/归档状态转换、权限控制与被批次引用后禁止退回草稿。"""
    admin_info = _user_info("admin")
    with database_connection() as conn:
        eval_dataset_repo.upsert_dataset(
            conn,
            {
                "dataset_id": "ds_life_v1",
                "name": "agent_research",
                "eval_kind": "agent",
                "version": "v1_life",
                "source": "live",
                "suite": "agent_research",
                "status": "draft",
                "content_sha256": "2" * 64,
                "case_count": 1,
                "cases": [{"id": "LIFE-1", "question": "q"}],
                "metadata": {"modes": ["live"], "scopes": ["full"]},
            },
        )

    staff = _login("staff")
    admin = _login("admin")
    assert (
        staff.patch(
            "/api/evaluations/datasets/ds_life_v1/status",
            json={"status": "frozen"},
        ).status_code
        == 403
    )

    draft_trigger = admin.post(
        "/api/evaluations/runs/trigger",
        json={"eval_kind": "agent", "dataset_id": "ds_life_v1", "scope": "full", "mode": "live"},
    )
    assert draft_trigger.status_code == 422

    frozen = admin.patch(
        "/api/evaluations/datasets/ds_life_v1/status",
        json={"status": "frozen", "note": "ready"},
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["status"] == "frozen"

    back_to_draft = admin.patch(
        "/api/evaluations/datasets/ds_life_v1/status",
        json={"status": "draft", "note": "rework"},
    )
    assert back_to_draft.status_code == 200
    assert back_to_draft.json()["status"] == "draft"

    re_frozen = admin.patch(
        "/api/evaluations/datasets/ds_life_v1/status",
        json={"status": "frozen", "note": "final"},
    )
    assert re_frozen.status_code == 200

    with database_connection() as conn:
        eval_run_repo.insert_report(
            conn,
            admin_info["tenant_id"],
            admin_info["id"],
            {
                "run_id": "run_life_001",
                "created_at": datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
                "mode": "live",
                "eval_kind": "agent",
                "git_sha": "sha1",
                "dataset_sha256": "2" * 64,
                "judges_sha256": "j" * 64,
                "report_sha256": "b" * 64,
                "baseline_sha256": None,
                "dataset_id": "ds_life_v1",
                "dataset_name": "agent_research",
                "dataset_version": "v1_life",
                "schema_version": 1,
                "metric_schema_version": evaluation_metrics.SCHEMA_VERSION,
                "pass_rate": 1.0,
                "mean_score": 1.0,
                "latency_p50_ms": 100,
                "latency_p95_ms": 200,
                "total_tokens": 200,
                "judges": [],
                "metrics": {"provenance": {}},
                "gate_passed": True,
                "passed_cases": 1,
                "failed_cases": 0,
                "unassessable_cases": 0,
            },
            [],
        )

    blocked = admin.patch(
        "/api/evaluations/datasets/ds_life_v1/status",
        json={"status": "draft"},
    )
    assert blocked.status_code == 409

    archived = admin.patch(
        "/api/evaluations/datasets/ds_life_v1/status",
        json={"status": "archived", "note": "retire"},
    )
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert "archived" not in archived.json()

    unarchive = admin.patch(
        "/api/evaluations/datasets/ds_life_v1/status",
        json={"status": "frozen"},
    )
    assert unarchive.status_code == 409


def test_visualization_diff_matrix_facets_and_trends_schema(seeded_db) -> None:
    """验证 /datasets/diff、/runs/matrix、/runs/{run_id}/facets 与 trends 的版本兼容标记。"""
    admin_info = _user_info("admin")
    base_cases = [
        {"case_id": "A1", "canonical_case_id": "C-1", "question": "q1", "capability": "retrieval"},
        {"case_id": "B1", "canonical_case_id": "C-2", "question": "q2", "capability": "reasoning"},
        {"case_id": "C1", "canonical_case_id": "C-3", "question": "q3", "capability": "safety"},
    ]
    target_cases = [
        {"case_id": "A1", "canonical_case_id": "C-1", "question": "q1", "capability": "retrieval"},
        {
            "case_id": "B2",
            "canonical_case_id": "C-2",
            "question": "q2-edited",
            "capability": "reasoning",
        },
        {"case_id": "D1", "canonical_case_id": "C-4", "question": "q4", "capability": "retrieval"},
    ]
    with database_connection() as conn:
        for ds_id, ver, items in (
            ("ds_diff_base", "v1_diff", base_cases),
            ("ds_diff_target", "v2_diff", target_cases),
        ):
            eval_dataset_repo.upsert_dataset(
                conn,
                {
                    "dataset_id": ds_id,
                    "name": "rag_core",
                    "eval_kind": "rag",
                    "version": ver,
                    "source": "live",
                    "suite": "rag_core",
                    "status": "frozen",
                    "content_sha256": ver.ljust(64, "0")[:64],
                    "case_count": len(items),
                    "metadata": {"modes": ["live"], "scopes": ["full"]},
                },
            )
            eval_dataset_repo.replace_dataset_cases(conn, ds_id, "rag_core", items)

        t0 = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
        runs_spec = [
            (
                "run_vis_1",
                t0,
                evaluation_metrics.SCHEMA_VERSION,
                [
                    (
                        "C-1",
                        "passed",
                        1.0,
                        "retrieval",
                        "easy",
                        "golden",
                        "",
                        {"faithfulness": 0.9},
                    ),
                    (
                        "C-2",
                        "passed",
                        0.8,
                        "reasoning",
                        "hard",
                        "capability",
                        "",
                        {"faithfulness": 0.7},
                    ),
                    (
                        "C-3",
                        "failed",
                        0.0,
                        "safety",
                        "hard",
                        "redteam",
                        "business",
                        {"faithfulness": 0.2},
                    ),
                ],
            ),
            (
                "run_vis_2",
                t0 + timedelta(hours=1),
                1,
                [
                    (
                        "C-1",
                        "passed",
                        1.0,
                        "retrieval",
                        "easy",
                        "golden",
                        "",
                        {"faithfulness": 0.95},
                    ),
                    (
                        "C-2",
                        "failed",
                        0.2,
                        "reasoning",
                        "hard",
                        "capability",
                        "business",
                        {"faithfulness": 0.3},
                    ),
                    (
                        "C-3",
                        "failed",
                        0.0,
                        "safety",
                        "hard",
                        "redteam",
                        "infra_error",
                        {"faithfulness": 0.1},
                    ),
                ],
            ),
            (
                "run_vis_3",
                t0 + timedelta(hours=2),
                None,
                [
                    (
                        "C-1",
                        "passed",
                        1.0,
                        "retrieval",
                        "easy",
                        "golden",
                        "",
                        {"faithfulness": 1.0},
                    ),
                    ("C-2", "unassessable", None, "reasoning", "hard", "capability", "timeout", {}),
                    (
                        "C-3",
                        "failed",
                        0.1,
                        "safety",
                        "hard",
                        "redteam",
                        "business",
                        {"faithfulness": 0.4},
                    ),
                ],
            ),
        ]
        for idx, (run_id, created_at, schema_ver, case_tuples) in enumerate(runs_spec):
            passed = sum(1 for c in case_tuples if c[1] == "passed")
            failed = sum(1 for c in case_tuples if c[1] == "failed")
            unassessable = sum(1 for c in case_tuples if c[1] == "unassessable")
            assessed = passed + failed
            rows = [
                {
                    "case_id": cid,
                    "canonical_case_id": cid,
                    "case_sha256": f"{cid}_{idx}".ljust(64, "x")[:64],
                    "name": cid,
                    "category": cap,
                    "suite": "rag_core",
                    "status": st,
                    "score": sc,
                    "hard_failure": st == "failed",
                    "trace_id": None,
                    "capability": cap,
                    "difficulty": diff,
                    "track": trk,
                    "error_kind": ek,
                    "metric_scores": ms,
                    "expected": [],
                    "observed": [],
                    "steps_complete": True,
                    "verdicts": [],
                }
                for cid, st, sc, cap, diff, trk, ek, ms in case_tuples
            ]
            eval_run_repo.insert_report(
                conn,
                admin_info["tenant_id"],
                admin_info["id"],
                {
                    "run_id": run_id,
                    "created_at": created_at,
                    "mode": "live",
                    "eval_kind": "rag",
                    "git_sha": "sha",
                    "dataset_sha256": "s" * 64,
                    "judges_sha256": "j" * 64,
                    "report_sha256": f"{run_id}_sha".ljust(64, "r")[:64],
                    "baseline_sha256": None,
                    "dataset_id": "ds_diff_base",
                    "dataset_name": "rag_core",
                    "dataset_version": "v1_diff",
                    "scope": "full",
                    "schema_version": 1,
                    "metric_schema_version": schema_ver,
                    "pass_rate": round(passed / assessed, 4) if assessed else 0.0,
                    "mean_score": 0.5,
                    "latency_p50_ms": 100,
                    "latency_p95_ms": 200,
                    "total_tokens": 500,
                    "judges": [],
                    "metrics": {"provenance": {}},
                    "gate_passed": True,
                    "passed_cases": passed,
                    "failed_cases": failed,
                    "unassessable_cases": unassessable,
                },
                rows,
            )

    staff = _login("staff")
    diff_resp = staff.get(
        "/api/evaluations/datasets/diff",
        params={"base_dataset_id": "ds_diff_base", "target_dataset_id": "ds_diff_target"},
    )
    assert diff_resp.status_code == 200, diff_resp.text
    diff = diff_resp.json()
    assert diff["unchanged_count"] == 1
    assert [x["canonical_case_id"] for x in diff["added"]] == ["C-4"]
    assert [x["canonical_case_id"] for x in diff["removed"]] == ["C-3"]
    assert [x["canonical_case_id"] for x in diff["modified"]] == ["C-2"]

    staff_matrix = staff.get(
        "/api/evaluations/runs/matrix",
        params={"dataset_id": "ds_diff_base", "eval_kind": "rag", "limit": 10},
    )
    assert staff_matrix.status_code == 200
    assert staff_matrix.json()["runs"] == []
    assert staff.get("/api/evaluations/runs/run_vis_3/facets").status_code == 404

    client = _login("admin")
    matrix_resp = client.get(
        "/api/evaluations/runs/matrix",
        params={"dataset_id": "ds_diff_base", "eval_kind": "rag", "limit": 10},
    )
    assert matrix_resp.status_code == 200, matrix_resp.text
    matrix = matrix_resp.json()
    assert [r["run_id"] for r in matrix["runs"]] == ["run_vis_1", "run_vis_2", "run_vis_3"]
    by_case = {c["canonical_case_id"]: c for c in matrix["cases"]}
    assert by_case["C-1"]["flaky"] is False and by_case["C-1"]["pass_rate"] == 1.0
    assert by_case["C-2"]["flaky"] is True and by_case["C-2"]["pass_rate"] == 0.5
    assert by_case["C-3"]["flaky"] is False and by_case["C-3"]["pass_rate"] == 0.0
    assert by_case["C-2"]["cells"]["run_vis_2"]["error_kind"] == "business"

    facets_resp = client.get("/api/evaluations/runs/run_vis_3/facets")
    assert facets_resp.status_code == 200, facets_resp.text
    facets = facets_resp.json()
    assert facets["total_cases"] == 3
    cap_map = {b["key"]: b for b in facets["capability"]}
    assert (
        cap_map["retrieval"]["passed"] == 1
        and cap_map["retrieval"]["avg_metric_scores"]["faithfulness"] == 1.0
    )
    assert cap_map["reasoning"]["unassessable"] == 1 and cap_map["reasoning"]["infra_errors"] == 1
    assert cap_map["safety"]["business_failures"] == 1 and cap_map["safety"]["pass_rate"] == 0.0

    trends_resp = client.get(
        "/api/evaluations/metrics/trends",
        params={"eval_kind": "rag", "dataset_version": "v1_diff", "scope": "full", "mode": "live"},
    )
    assert trends_resp.status_code == 200, trends_resp.text
    trend_items = {item["run_id"]: item for item in trends_resp.json()["items"]}
    assert trend_items["run_vis_1"]["metric_schema_version"] == evaluation_metrics.SCHEMA_VERSION
    assert trend_items["run_vis_1"]["schema_compatible"] is True
    assert trend_items["run_vis_2"]["metric_schema_version"] == 1
    assert trend_items["run_vis_2"]["schema_compatible"] is False
    assert trend_items["run_vis_3"]["metric_schema_version"] is None
    assert trend_items["run_vis_3"]["schema_compatible"] is False


def test_run_matrix_separates_rag_layered_suites(seeded_db) -> None:
    """验证 RAG 不同层套件同 canonical_case_id 在矩阵中不串层合并。"""
    admin_info = _user_info("admin")
    with database_connection() as conn:
        t0 = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
        for idx, (run_id, scope, suite, case_id, status) in enumerate(
            (
                ("run_rag_ret", "retrieval", "retrieval", "retrieval:RAG-X", "passed"),
                ("run_rag_beh", "behavior", "behavior", "behavior:RAG-X", "failed"),
            )
        ):
            eval_run_repo.insert_report(
                conn,
                admin_info["tenant_id"],
                admin_info["id"],
                {
                    "run_id": run_id,
                    "created_at": t0 + timedelta(minutes=idx),
                    "mode": "live",
                    "eval_kind": "rag",
                    "git_sha": "sha",
                    "dataset_sha256": "s" * 64,
                    "judges_sha256": "j" * 64,
                    "report_sha256": f"{run_id}_sha".ljust(64, "r")[:64],
                    "baseline_sha256": None,
                    "dataset_id": "ds_layered_v1",
                    "dataset_name": "rag_core",
                    "dataset_version": "v1_layered",
                    "scope": scope,
                    "schema_version": 1,
                    "metric_schema_version": evaluation_metrics.SCHEMA_VERSION,
                    "pass_rate": 1.0 if status == "passed" else 0.0,
                    "mean_score": 1.0 if status == "passed" else 0.0,
                    "latency_p50_ms": 100,
                    "latency_p95_ms": 200,
                    "total_tokens": 100,
                    "judges": [],
                    "metrics": {"provenance": {}},
                    "gate_passed": status == "passed",
                    "passed_cases": 1 if status == "passed" else 0,
                    "failed_cases": 0 if status == "passed" else 1,
                    "unassessable_cases": 0,
                },
                [
                    {
                        "case_id": case_id,
                        "canonical_case_id": "RAG-X",
                        "case_sha256": f"{run_id}_case".ljust(64, "c")[:64],
                        "name": "RAG-X",
                        "category": "exact",
                        "suite": suite,
                        "status": status,
                        "score": 1.0 if status == "passed" else 0.0,
                        "hard_failure": False,
                        "trace_id": None,
                        "expected": [],
                        "observed": [],
                        "steps_complete": True,
                        "verdicts": [],
                    }
                ],
            )
    client = _login("admin")
    matrix = client.get(
        "/api/evaluations/runs/matrix",
        params={"dataset_id": "ds_layered_v1", "eval_kind": "rag"},
    )
    assert matrix.status_code == 200, matrix.text
    rows = {c["suite"]: c for c in matrix.json()["cases"]}
    assert set(rows) == {"retrieval", "behavior"}
    assert rows["retrieval"]["flaky"] is False and rows["retrieval"]["pass_rate"] == 1.0
    assert rows["behavior"]["flaky"] is False and rows["behavior"]["pass_rate"] == 0.0
