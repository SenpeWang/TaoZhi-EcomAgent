"""评测算法版本、基线与受控写入审计留痕 SQL 仓储。"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb

from taozhi.infrastructure.persistence.database import fetch_all, fetch_one


def _user_identity(conn: Any, tenant_id: str, user_id: str) -> tuple[str | None, str | None]:
    """查询指定租户下用户的展示名与登录名。"""
    row = fetch_one(
        conn,
        "SELECT display_name, username FROM users WHERE tenant_id=%s AND id=%s",
        (tenant_id, user_id),
    )
    if not row:
        return None, None
    return row.get("display_name"), row.get("username")


def profiles(
    conn: Any,
    tenant_id: str,
    owner_id: str | None,
    *,
    eval_kind: str | None = None,
    dataset_version: str | None = None,
) -> list[dict]:
    """列出不可变算法版本（技术栈 + 检索参数 + Prompt 快照）及关联批次聚合指标。"""
    join_filter = "r.tenant_id=p.tenant_id AND r.profile_id=p.profile_id"
    params: list[Any] = []
    if owner_id is not None:
        join_filter += " AND r.owner_id=%s"
        params.append(owner_id)
    filters = ["p.tenant_id=%s"]
    params.append(tenant_id)
    if eval_kind is not None:
        filters.append("p.eval_kind=%s")
        params.append(eval_kind)
    if dataset_version is not None:
        filters.append("r.dataset_version=%s")
        params.append(dataset_version)
    return fetch_all(
        conn,
        f"""
        SELECT p.profile_id, p.eval_kind, p.version_no, p.version_tag, p.digest, p.git_sha, p.dataset_version,
               p.tech_stack, p.retrieval_params, p.prompt_snapshots, p.prompt_sha256, p.notes,
               p.created_by, u.display_name AS created_by_name, u.username AS created_by_username,
               p.created_at,
               count(r.run_id) AS batch_count, avg(r.pass_rate) AS avg_pass_rate,
               avg(r.mean_score) AS avg_mean_score, avg(r.latency_p50_ms) AS avg_latency_p50_ms,
               avg(r.total_tokens) AS avg_tokens
        FROM eval_profiles p
        LEFT JOIN users u ON (u.tenant_id, u.id) = (p.tenant_id, p.created_by)
        LEFT JOIN eval_runs r ON {join_filter}
        WHERE {" AND ".join(filters)}
        GROUP BY p.profile_id, p.eval_kind, p.version_no, p.version_tag, p.digest, p.git_sha, p.dataset_version,
                 p.tech_stack, p.retrieval_params, p.prompt_snapshots, p.prompt_sha256, p.notes,
                 p.created_by, u.display_name, u.username, p.created_at
        ORDER BY p.version_no DESC, p.created_at DESC
    """,
        tuple(params),
    )


def profile_by_id(conn: Any, tenant_id: str, profile_id: str) -> dict | None:
    """按主键查询指定租户下的算法版本。"""
    return fetch_one(
        conn,
        "SELECT p.*, u.display_name AS created_by_name, u.username AS created_by_username "
        "FROM eval_profiles p LEFT JOIN users u ON (u.tenant_id, u.id) = (p.tenant_id, p.created_by) "
        "WHERE p.tenant_id=%s AND p.profile_id=%s",
        (tenant_id, profile_id),
    )


def profile_by_digest(conn: Any, tenant_id: str, eval_kind: str, digest: str) -> dict | None:
    """按摘要查询已登记的算法版本，用于同一算法快照复用版本号。"""
    return fetch_one(
        conn,
        "SELECT p.*, u.display_name AS created_by_name, u.username AS created_by_username "
        "FROM eval_profiles p LEFT JOIN users u ON (u.tenant_id, u.id) = (p.tenant_id, p.created_by) "
        "WHERE p.tenant_id=%s AND p.eval_kind=%s AND p.digest=%s",
        (tenant_id, eval_kind, digest),
    )


def algorithm_digest(payload: dict[str, Any]) -> str:
    """计算算法版本摘要：代码、模型路由、检索参数与 Prompt 快照共同决定版本。"""
    canonical = json.dumps(
        {
            "git_sha": payload.get("git_sha") or "",
            "tech_stack": payload.get("tech_stack") or {},
            "retrieval_params": payload.get("retrieval_params") or {},
            "prompt_snapshots": payload.get("prompt_snapshots") or {},
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    return sha256(canonical).hexdigest()


def insert_audit_log(
    conn: Any,
    tenant_id: str,
    actor_id: str,
    action: str,
    target_id: str,
    summary: dict[str, Any],
    *,
    git_sha: str | None = None,
) -> str:
    """记录受控写入操作的审计留痕。"""
    audit_id = f"aud_{uuid4().hex[:16]}"
    conn.execute(
        """
        INSERT INTO eval_audit_logs(audit_id, tenant_id, actor_id, action, target_id, git_sha, summary)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """,
        (audit_id, tenant_id, actor_id, action, target_id, git_sha, Jsonb(summary)),
    )
    return audit_id


def audit_logs(
    conn: Any, tenant_id: str, *, action: str | None, before: tuple | None, limit: int
) -> list[dict]:
    """按租户读取受控写入审计留痕，时间倒序分页。"""
    clauses = [
        "SELECT l.audit_id, l.tenant_id, l.actor_id, u.display_name AS actor_name, "
        "u.username AS actor_username, l.action, l.target_id, l.git_sha, l.summary, l.created_at "
        "FROM eval_audit_logs l "
        "LEFT JOIN users u ON (u.tenant_id, u.id) = (l.tenant_id, l.actor_id) "
        "WHERE l.tenant_id=%s"
    ]
    params: list[Any] = [tenant_id]
    if action is not None:
        clauses.append("AND l.action=%s")
        params.append(action)
    if before is not None:
        clauses.append("AND (l.created_at,l.audit_id)<(%s,%s)")
        params.extend(before)
    clauses.append("ORDER BY l.created_at DESC, l.audit_id DESC LIMIT %s")
    return fetch_all(conn, " ".join(clauses), (*params, limit))


def insert_profile(conn: Any, tenant_id: str, actor_id: str, payload: dict) -> dict:
    """登记算法版本：同摘要复用已有版本，显式版本标签重复则拒绝。"""
    eval_kind = payload["eval_kind"]
    digest = algorithm_digest(payload)
    existing = profile_by_digest(conn, tenant_id, eval_kind, digest)
    if existing is not None:
        return {
            **existing,
            "batch_count": 0,
            "avg_pass_rate": None,
            "avg_mean_score": None,
            "avg_latency_p50_ms": None,
            "avg_tokens": None,
            "created": False,
        }
    conn.execute("SELECT id FROM tenants WHERE id=%s FOR UPDATE", (tenant_id,))
    version_no = fetch_one(
        conn,
        "SELECT COALESCE(MAX(version_no),0)+1 AS n FROM eval_profiles WHERE tenant_id=%s AND eval_kind=%s",
        (tenant_id, eval_kind),
    )["n"]
    version_tag = payload.get("version_tag") or f"algo-v{version_no}"
    prompt_sha256 = sha256(
        json.dumps(
            payload.get("prompt_snapshots") or {}, sort_keys=True, ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()
    profile_id = f"prof_{eval_kind}_{uuid4().hex[:12]}"
    inserted = conn.execute(
        """
        INSERT INTO eval_profiles(
            profile_id, tenant_id, eval_kind, version_no, version_tag, digest, git_sha, dataset_version,
            tech_stack, retrieval_params, prompt_snapshots, prompt_sha256, notes, created_by
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, eval_kind, version_tag) DO NOTHING
        RETURNING profile_id, eval_kind, version_no, version_tag, digest, git_sha, dataset_version, tech_stack,
                  retrieval_params, prompt_snapshots, prompt_sha256, notes, created_by, created_at
    """,
        (
            profile_id,
            tenant_id,
            eval_kind,
            version_no,
            version_tag,
            digest,
            payload.get("git_sha"),
            payload.get("dataset_version") or "",
            Jsonb(payload.get("tech_stack") or {}),
            Jsonb(payload.get("retrieval_params") or {}),
            Jsonb(payload.get("prompt_snapshots") or {}),
            prompt_sha256,
            payload.get("notes") or "",
            actor_id,
        ),
    ).fetchone()
    if inserted is None:
        raise ValueError("该评测类型下已存在同名版本标签，历史版本不可覆盖")
    insert_audit_log(
        conn,
        tenant_id,
        actor_id,
        "register_profile",
        profile_id,
        {
            "eval_kind": eval_kind,
            "version_tag": version_tag,
            "version_no": version_no,
            "digest": digest,
        },
    )
    created_by_name, created_by_username = _user_identity(conn, tenant_id, actor_id)
    return {
        **inserted,
        "created_by_name": created_by_name,
        "created_by_username": created_by_username,
        "batch_count": 0,
        "avg_pass_rate": None,
        "avg_mean_score": None,
        "avg_latency_p50_ms": None,
        "avg_tokens": None,
        "created": True,
    }


def baselines(
    conn: Any,
    tenant_id: str,
    *,
    eval_kind: str | None = None,
    dataset_version: str | None = None,
    include_history: bool = True,
) -> list[dict]:
    """列出 active 与历史基线，附带对应批次的指标与算法版本。"""
    clauses = [
        """
        SELECT b.baseline_id, b.eval_kind, b.dataset_id, b.dataset_version, b.scope, b.mode, b.run_id,
               b.note, b.created_by, u.display_name AS created_by_name, u.username AS created_by_username,
               b.created_at, b.active, b.superseded_at,
               r.created_at AS run_created_at, r.gate_passed AS run_gate_passed, r.pass_rate AS run_pass_rate,
               r.mode AS run_mode, r.git_sha AS run_git_sha, r.report_sha256 AS run_report_sha256,
               p.version_tag AS algorithm_version
        FROM eval_baselines b
        LEFT JOIN users u ON (u.tenant_id, u.id) = (b.tenant_id, b.created_by)
        JOIN eval_runs r ON (r.tenant_id,r.run_id)=(b.tenant_id,b.run_id)
        LEFT JOIN eval_profiles p ON p.profile_id=r.profile_id
        WHERE b.tenant_id=%s
    """
    ]
    params: list[Any] = [tenant_id]
    if eval_kind is not None:
        clauses.append("AND b.eval_kind=%s")
        params.append(eval_kind)
    if dataset_version is not None:
        clauses.append("AND b.dataset_version=%s")
        params.append(dataset_version)
    if not include_history:
        clauses.append("AND b.active")
    clauses.append("ORDER BY b.active DESC, b.created_at DESC LIMIT 200")
    return fetch_all(conn, " ".join(clauses), tuple(params))


def active_baseline(
    conn: Any, tenant_id: str, *, eval_kind: str, dataset_version: str, scope: str, mode: str
) -> dict | None:
    """读取某数据集版本 + 口径 + 方式的唯一 active 基线批次。"""
    return fetch_one(
        conn,
        """
        SELECT b.baseline_id, b.note, b.created_at AS baseline_created_at, r.*
        FROM eval_baselines b JOIN eval_runs r ON (r.tenant_id,r.run_id)=(b.tenant_id,b.run_id)
        WHERE b.tenant_id=%s AND b.eval_kind=%s AND b.dataset_version=%s AND b.scope=%s AND b.mode=%s AND b.active
    """,
        (tenant_id, eval_kind, dataset_version, scope, mode),
    )


def set_baseline(conn: Any, tenant_id: str, actor_id: str, *, run: dict, note: str) -> dict:
    """把指定批次设为该数据集版本 + 口径 + 方式的 active 基线，旧基线保留历史。"""
    conn.execute(
        """
        UPDATE eval_baselines SET active=false, superseded_at=now()
        WHERE tenant_id=%s AND eval_kind=%s AND dataset_version=%s AND scope=%s AND mode=%s AND active
    """,
        (tenant_id, run["eval_kind"], run["dataset_version"], run["scope"], run["mode"]),
    )
    baseline_id = f"base_{run['eval_kind']}_{uuid4().hex[:12]}"
    row = fetch_one(
        conn,
        """
        INSERT INTO eval_baselines(baseline_id, tenant_id, eval_kind, dataset_id, dataset_version, scope, mode,
                                   run_id, note, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING baseline_id, eval_kind, dataset_id, dataset_version, scope, mode, run_id, note, created_by,
                  created_at, active
    """,
        (
            baseline_id,
            tenant_id,
            run["eval_kind"],
            run["dataset_id"],
            run["dataset_version"],
            run["scope"],
            run["mode"],
            run["run_id"],
            note,
            actor_id,
        ),
    )
    insert_audit_log(
        conn,
        tenant_id,
        actor_id,
        "set_baseline",
        run["run_id"],
        {
            "baseline_id": baseline_id,
            "dataset_id": run["dataset_id"],
            "dataset_version": run["dataset_version"],
            "scope": run["scope"],
            "mode": run["mode"],
            "note": note,
        },
    )
    created_by_name, created_by_username = _user_identity(conn, tenant_id, actor_id)
    return {
        **row,
        "created_by_name": created_by_name,
        "created_by_username": created_by_username,
    }
