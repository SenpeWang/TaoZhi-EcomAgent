"""评测中心接口离线契约回归：校验路由响应模型、状态码与人员展示字段透出，不依赖数据库。"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from taozhi.domain.entities import Principal
from taozhi.domain.interfaces.ports import get_evaluation_store
from taozhi.interface.auth import identity
from taozhi.interface.routers import evaluations
from taozhi.interface.schemas.evaluation import EvaluationBaseline, EvaluationProfile


def _admin_principal() -> Principal:
    """构造具备评测写入权限的系统管理员主体。"""
    nodes = {
        "org_root": {
            "id": "org_root",
            "name": "示例电商集团",
            "kind": "company",
            "parent_id": None,
        }
    }
    return Principal(
        "user_067b70752525f28930e9b2da",
        "tenant_1",
        "admin",
        "系统管理员",
        3,
        1,
        False,
        [{"node_id": "org_root", "role": "boss"}],
        nodes,
    )


def _evaluation_app() -> FastAPI:
    """构建挂载评测路由与离线替身仓储的测试 FastAPI 应用。"""
    now = datetime(2026, 12, 18, 2, 58, tzinfo=timezone.utc)
    run_row = {
        "run_id": "run_agent_v1_001",
        "owner_id": "user_067b70752525f28930e9b2da",
        "owner_name": "系统管理员",
        "owner_username": "admin",
        "created_at": now,
        "mode": "live",
        "scope": "full",
        "git_sha": "abc1234",
        "dataset_sha256": "d" * 64,
        "judges_sha256": "j" * 64,
        "transcript_sha256": None,
        "counterexamples_sha256": None,
        "model_config_sha256": None,
        "comparable_raw": "true",
        "dataset_status": "frozen",
        "gate_passed": True,
        "total_cases": 1,
        "passed_cases": 1,
        "failed_cases": 0,
        "unassessable_cases": 0,
        "dataset_id": "v1_20261123_agent",
        "dataset_name": "V1 Agent 调研基准集",
        "dataset_version": "v1_20261123",
        "dataset_snapshot_id": None,
        "run_seq": 1,
        "parent_run_id": None,
        "trigger_note": None,
        "eval_kind": "agent",
        "profile_id": "prof_agent_001",
        "profile_version_tag": "v1-agent-baseline",
        "profile_version_no": 1,
        "is_baseline": False,
        "report_available": False,
        "pass_rate": 1.0,
        "mean_score": 1.0,
        "latency_p50_ms": 120,
        "latency_p95_ms": 240,
        "total_tokens": 500,
        "judges": [],
        "metrics": {"provenance": {}},
        "report_sha256": "r" * 64,
        "baseline_sha256": None,
        "metric_schema_version": 5,
    }
    profile_row = {
        "profile_id": "prof_agent_001",
        "eval_kind": "agent",
        "version_no": 1,
        "version_tag": "v1-agent-baseline",
        "digest": "p" * 64,
        "git_sha": "abc1234",
        "dataset_version": "v1_20261123",
        "tech_stack": {"model": "sensenova-6.9-flash"},
        "retrieval_params": {"max_turns": 5},
        "prompt_snapshots": {"orchestrator": "strict"},
        "prompt_sha256": "s" * 64,
        "notes": "V1 基准配置",
        "created_by": "user_067b70752525f28930e9b2da",
        "created_by_name": "系统管理员",
        "created_by_username": "admin",
        "created_at": now,
        "created": True,
        "batch_count": 1,
        "avg_pass_rate": 1.0,
        "avg_mean_score": 1.0,
        "avg_latency_p50_ms": 120.0,
        "avg_tokens": 500.0,
    }
    baseline_row = {
        "baseline_id": "base_agent_13646e3635df",
        "eval_kind": "agent",
        "dataset_id": "v1_20261123_agent",
        "dataset_version": "v1_20261123",
        "scope": "full",
        "mode": "live",
        "run_id": "run_agent_v1_001",
        "note": "基线校验",
        "created_by": "user_067b70752525f28930e9b2da",
        "created_by_name": "系统管理员",
        "created_by_username": "admin",
        "created_at": now,
        "active": True,
        "superseded_at": None,
        "run_created_at": now,
        "run_gate_passed": True,
        "run_pass_rate": 1.0,
        "run_git_sha": "abc1234",
        "run_report_sha256": "r" * 64,
        "algorithm_version": "v1-agent-baseline",
    }
    audit_row = {
        "audit_id": "aud_001",
        "tenant_id": "tenant_1",
        "actor_id": "user_067b70752525f28930e9b2da",
        "actor_name": "系统管理员",
        "actor_username": "admin",
        "action": "set_baseline",
        "target_id": "run_agent_v1_001",
        "git_sha": "abc1234",
        "summary": {"baseline_id": "base_agent_13646e3635df"},
        "created_at": now,
    }
    store = SimpleNamespace(
        connection=nullcontext,
        eval_profile_repo=SimpleNamespace(
            insert_profile=lambda *_args, **_kwargs: dict(profile_row),
            profiles=lambda *_args, **_kwargs: [dict(profile_row)],
            set_baseline=lambda *_args, **_kwargs: dict(baseline_row),
            baselines=lambda *_args, **_kwargs: [dict(baseline_row)],
            audit_logs=lambda *_args, **_kwargs: [dict(audit_row)],
        ),
        eval_run_repo=SimpleNamespace(
            runs=lambda *_args, **_kwargs: [dict(run_row)],
            get_run=lambda *_args, **_kwargs: dict(run_row),
        ),
    )
    app = FastAPI()
    app.include_router(evaluations.router)
    app.include_router(evaluations.catalog)
    app.include_router(evaluations.jobs)
    app.include_router(evaluations.metrics)
    app.dependency_overrides[identity] = _admin_principal
    app.dependency_overrides[get_evaluation_store] = lambda: store
    return app


def test_evaluation_json_routes_declare_response_models_and_status_codes() -> None:
    """所有评测中心 JSON 路由必须显式声明 response_model 与创建状态码。"""
    excluded = {
        "/api/evaluations/datasets/{dataset_id}/files",
        "/api/evaluations/runs/{run_id}/report",
        "/api/evaluations/jobs/{job_id}/cancel",
    }
    found: dict[tuple[str, str], APIRoute] = {}
    for subrouter in (
        evaluations.router,
        evaluations.catalog,
        evaluations.jobs,
        evaluations.metrics,
    ):
        for route in subrouter.routes:
            if not isinstance(route, APIRoute) or not route.path.startswith("/api/evaluations"):
                continue
            for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
                found[(method, route.path)] = route
                if route.path not in excluded:
                    assert route.response_model is not None, (
                        f"{method} {route.path} 缺少 response_model"
                    )

    create_profile = found[("POST", "/api/evaluations/profiles")]
    assert create_profile.status_code == 201
    assert create_profile.response_model is EvaluationProfile

    set_baseline = found[("POST", "/api/evaluations/baselines")]
    assert set_baseline.status_code == 201
    assert set_baseline.response_model is EvaluationBaseline


def test_evaluation_http_responses_preserve_user_display_identities() -> None:
    """验证评测中心核心读写接口经 FastAPI 序列化后保留操作人与发起人展示名字段。"""
    client = TestClient(_evaluation_app())

    created_profile = client.post(
        "/api/evaluations/profiles",
        json={
            "eval_kind": "agent",
            "version_tag": "v1-agent-baseline",
            "tech_stack": {"model": "sensenova-6.9-flash"},
        },
    )
    assert created_profile.status_code == 201, created_profile.text
    assert created_profile.json()["created_by_name"] == "系统管理员"
    assert created_profile.json()["created_by_username"] == "admin"

    profiles_list = client.get("/api/evaluations/profiles?eval_kind=agent")
    assert profiles_list.status_code == 200
    assert profiles_list.json()["items"][0]["created_by_name"] == "系统管理员"
    assert profiles_list.json()["items"][0]["created_by_username"] == "admin"

    runs_list = client.get("/api/evaluations/runs?eval_kind=agent")
    assert runs_list.status_code == 200
    assert runs_list.json()["items"][0]["owner_name"] == "系统管理员"
    assert runs_list.json()["items"][0]["owner_username"] == "admin"

    created_baseline = client.post(
        "/api/evaluations/baselines",
        json={"run_id": "run_agent_v1_001", "note": "基线校验"},
    )
    assert created_baseline.status_code == 201, created_baseline.text
    assert created_baseline.json()["created_by_name"] == "系统管理员"
    assert created_baseline.json()["created_by_username"] == "admin"

    baselines_list = client.get("/api/evaluations/baselines?eval_kind=agent")
    assert baselines_list.status_code == 200
    assert baselines_list.json()["items"][0]["created_by_name"] == "系统管理员"
    assert baselines_list.json()["items"][0]["created_by_username"] == "admin"

    audit_list = client.get("/api/evaluations/audit-logs")
    assert audit_list.status_code == 200
    assert audit_list.json()["items"][0]["actor_name"] == "系统管理员"
    assert audit_list.json()["items"][0]["actor_username"] == "admin"
