"""评测批次、逐例判定、原始报告元数据、回归矩阵与分面查询 SQL 仓储。"""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from taozhi.infrastructure.persistence.database import fetch_all, fetch_one
from taozhi.infrastructure.persistence.eval_dataset_repo import upsert_dataset

_RUN = """
    SELECT r.run_id, r.owner_id, u.display_name AS owner_name, u.username AS owner_username, r.created_at, r.mode, r.git_sha,
           r.dataset_sha256, r.judges_sha256, r.gate_passed, r.passed_cases, r.failed_cases, r.unassessable_cases,
           r.metrics->'provenance'->>'transcript_sha256' AS transcript_sha256,
           r.metrics->'provenance'->>'counterexamples_sha256' AS counterexamples_sha256,
           r.metrics->'provenance'->>'model_config_sha256' AS model_config_sha256,
           r.metrics->'provenance'->>'comparable' AS comparable_raw,
           r.passed_cases+r.failed_cases+r.unassessable_cases AS total_cases, r.metrics, r.report_sha256, r.baseline_sha256,
            r.dataset_id, d.name AS dataset_name, d.version AS dataset_version,
            d.status AS dataset_status,
            r.dataset_snapshot_id, r.run_seq, r.parent_run_id, r.trigger_note,
            r.eval_kind, r.profile_id, p.version_tag AS profile_version_tag, p.version_no AS profile_version_no,
            r.scope, r.pass_rate, r.mean_score, r.latency_p50_ms, r.latency_p95_ms,
            r.total_tokens, r.judges, r.metric_schema_version,
            (b.baseline_id IS NOT NULL) AS is_baseline,
           (rp.run_id IS NOT NULL) AS report_available
    FROM eval_runs r JOIN users u ON (u.tenant_id,u.id)=(r.tenant_id,r.owner_id)
    LEFT JOIN eval_datasets d ON d.dataset_id=r.dataset_id
    LEFT JOIN eval_profiles p ON p.profile_id=r.profile_id
    LEFT JOIN eval_baselines b ON b.tenant_id=r.tenant_id AND b.run_id=r.run_id AND b.active
    LEFT JOIN eval_run_reports rp ON rp.tenant_id=r.tenant_id AND rp.run_id=r.run_id
    WHERE r.tenant_id=%s
"""
_CASE = "case_id,name,category,suite,status,score,hard_failure"


def _scope(tenant_id: str, owner_id: str | None) -> tuple[list[str], list]:
    """构造批次查询的公共 FROM/WHERE 片段与参数。

    Args:
        tenant_id: 租户编号。
        owner_id: 发起人编号；None 表示不过滤发起人。

    Returns:
        (SQL 片段列表, 参数列表) 二元组。
    """
    clauses, params = [_RUN], [tenant_id]
    if owner_id is not None:
        clauses.append("AND r.owner_id=%s")
        params.append(owner_id)
    return clauses, params


def runs(
    conn: Any,
    tenant_id: str,
    owner_id: str | None,
    *,
    eval_kind: str | None = None,
    mode: str | None,
    gate: bool | None,
    dataset_id: str | None = None,
    dataset_version: str | None = None,
    profile_id: str | None = None,
    scope: str | None = None,
    algorithm_version: str | None = None,
    baseline_only: bool = False,
    before: tuple | None,
    limit: int,
) -> list[dict]:
    """按可见范围、评测类型、数据集、算法版本与口径筛选批次。"""
    clauses, params = _scope(tenant_id, owner_id)
    if eval_kind is not None:
        clauses.append("AND r.eval_kind=%s")
        params.append(eval_kind)
    for column, value in (
        ("r.mode", mode),
        ("r.dataset_id", dataset_id),
        ("r.dataset_version", dataset_version),
        ("r.profile_id", profile_id),
        ("r.scope", scope),
        ("p.version_tag", algorithm_version),
    ):
        if value is not None:
            clauses.append(f"AND {column}=%s")
            params.append(value)
    if gate is not None:
        clauses.append("AND r.gate_passed=%s")
        params.append(gate)
    if baseline_only:
        clauses.append("AND b.baseline_id IS NOT NULL")
    if before is not None:
        clauses.append("AND (r.created_at,r.run_id)<(%s,%s)")
        params.extend(before)
    clauses.append("ORDER BY r.created_at DESC,r.run_id DESC LIMIT %s")
    return fetch_all(conn, " ".join(clauses), (*params, limit))


def trend_runs(
    conn: Any,
    tenant_id: str,
    owner_id: str | None,
    *,
    eval_kind: str | None,
    dataset_version: str | None,
    scope: str | None,
    mode: str | None,
    limit: int,
) -> list[dict]:
    """按时间正序取最近批次的主指标序列，供趋势与基线差值计算。"""
    clauses, params = _scope(tenant_id, owner_id)
    if eval_kind is not None:
        clauses.append("AND r.eval_kind=%s")
        params.append(eval_kind)
    if scope is not None:
        clauses.append("AND r.scope=%s")
        params.append(scope)
    if mode is not None:
        clauses.append("AND r.mode=%s")
        params.append(mode)
    if dataset_version is not None:
        clauses.append("AND d.version=%s")
        params.append(dataset_version)
    clauses.append("ORDER BY r.created_at DESC LIMIT %s")
    rows = fetch_all(conn, " ".join(clauses), (*params, limit))
    return list(reversed(rows))


def insert_run_report(
    conn: Any,
    tenant_id: str,
    run_id: str,
    *,
    object_key: str,
    digest: str,
    byte_size: int,
    content_type: str = "application/json",
) -> bool:
    """登记原始报告对象元数据；重复登记内容不一致时拒绝。"""
    existing = fetch_one(
        conn,
        "SELECT sha256 FROM eval_run_reports WHERE tenant_id=%s AND run_id=%s",
        (tenant_id, run_id),
    )
    if existing is not None:
        if existing["sha256"] != digest:
            raise ValueError("同一批次的原始报告内容不一致，拒绝覆盖")
        return False
    conn.execute(
        """
        INSERT INTO eval_run_reports(tenant_id, run_id, object_key, sha256, byte_size, content_type)
        VALUES (%s, %s, %s, %s, %s, %s)
    """,
        (tenant_id, run_id, object_key, digest, byte_size, content_type),
    )
    return True


def run_report(conn: Any, tenant_id: str, run_id: str) -> dict | None:
    """读取批次原始报告的对象位置与校验摘要。"""
    return fetch_one(
        conn,
        "SELECT object_key, sha256, byte_size, content_type FROM eval_run_reports "
        "WHERE tenant_id=%s AND run_id=%s",
        (tenant_id, run_id),
    )


def get_run(
    conn: Any,
    tenant_id: str,
    owner_id: str | None,
    *,
    run_id: str | None = None,
    report_digest: str | None = None,
) -> dict | None:
    """按批次编号或报告摘要读取可见范围内的评测批次。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        owner_id: 可见范围限定的发起人编号；为 None 表示租户内全量。
        run_id: 批次编号；与 report_digest 二选一。
        report_digest: 报告摘要，用于按批次自带基线摘要反查基线批次。

    Returns:
        批次行；未命中时返回 None。
    """
    clauses, params = _scope(tenant_id, owner_id)
    if run_id is not None:
        clauses.append("AND r.run_id=%s")
        params.append(run_id)
    else:
        clauses.append("AND r.report_sha256=%s")
        params.append(report_digest)
    return fetch_one(conn, " ".join(clauses), tuple(params))


def run_by_id(conn: Any, tenant_id: str, run_id: str) -> dict | None:
    """按租户读取批次（不做发起人可见范围过滤，供后台任务使用）。"""
    return fetch_one(conn, " ".join([_RUN, "AND r.run_id=%s"]), (tenant_id, run_id))


def next_run_seq(
    conn: Any, tenant_id: str, dataset_id: str, eval_kind: str, scope: str, mode: str
) -> int:
    """分配同一分组内的下一个运行序号（调用方负责事务与并发锁）。"""
    row = fetch_one(
        conn,
        """
        SELECT COALESCE(MAX(run_seq), 0) + 1 AS next_seq
        FROM eval_runs
        WHERE tenant_id=%s AND dataset_id=%s AND eval_kind=%s AND scope=%s AND mode=%s
    """,
        (tenant_id, dataset_id, eval_kind, scope, mode),
    )
    return int(row["next_seq"])


def runs_missing_snapshot(conn: Any, tenant_id: str) -> list[dict]:
    """读取尚未关联数据集内容快照的存量批次，按分组与创建时间排序。"""
    return fetch_all(
        conn,
        """
        SELECT run_id, dataset_id, dataset_version, dataset_sha256, eval_kind, scope, mode, created_at
        FROM eval_runs
        WHERE tenant_id=%s AND dataset_snapshot_id IS NULL
        ORDER BY dataset_id, eval_kind, scope, mode, created_at, run_id
    """,
        (tenant_id,),
    )


def set_run_snapshot(
    conn: Any, tenant_id: str, run_id: str, snapshot_id: str, run_seq: int
) -> None:
    """把批次关联到数据集内容快照并写入分配到的运行序号。"""
    conn.execute(
        """
        UPDATE eval_runs SET dataset_snapshot_id=%s, run_seq=%s
        WHERE tenant_id=%s AND run_id=%s
    """,
        (snapshot_id, run_seq, tenant_id, run_id),
    )


def cases(
    conn: Any,
    tenant_id: str,
    run_id: str,
    *,
    status: str | None,
    suite: str | None,
    after: str | None,
    limit: int,
) -> list[dict]:
    """按状态与用例分组读取批次逐例判定，case_id 正序分页。"""
    clauses = [f"SELECT {_CASE} FROM eval_case_results WHERE tenant_id=%s AND run_id=%s"]
    params: list[Any] = [tenant_id, run_id]
    if status is not None:
        clauses.append("AND status=%s")
        params.append(status)
    if suite is not None:
        clauses.append("AND suite=%s")
        params.append(suite)
    if after is not None:
        clauses.append("AND case_id>%s")
        params.append(after)
    clauses.append("ORDER BY case_id LIMIT %s")
    return fetch_all(conn, " ".join(clauses), (*params, limit))


def case_detail(conn: Any, tenant_id: str, run_id: str, case_id: str) -> dict | None:
    """读取单个用例的判定明细与来源链路标识。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        run_id: 批次编号。
        case_id: 用例编号。

    Returns:
        用例判定行；不存在时返回 None。
    """
    return fetch_one(
        conn,
        f"SELECT {_CASE},expected,observed,steps_complete,verdicts,trace_id FROM eval_case_results "
        "WHERE tenant_id=%s AND run_id=%s AND case_id=%s",
        (tenant_id, run_id, case_id),
    )


def comparison_rows(conn: Any, tenant_id: str, run_id: str) -> list[dict]:
    """读取批次逐例状态与定义摘要，供两批次逐例配对比较。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        run_id: 批次编号。

    Returns:
        按用例编号排序的逐例状态行。
    """
    return fetch_all(
        conn,
        "SELECT case_id,case_sha256,suite,status FROM eval_case_results "
        "WHERE tenant_id=%s AND run_id=%s ORDER BY case_id",
        (tenant_id, run_id),
    )


def trace_link(conn: Any, tenant_id: str, owner_id: str | None, trace_id: str) -> dict | None:
    """按 trace 编号反查唯一关联的问答或调研任务。

    Args:
        conn: 数据库连接。
        tenant_id: 租户编号。
        owner_id: 可见范围限定的发起人编号；None 表示租户内全量。
        trace_id: 执行链路编号。

    Returns:
        含 task_id 与 trace_id 的关联行；命中不唯一时返回 None。
    """
    sql = (
        "SELECT DISTINCT j.id AS task_id, s.trace_id FROM task_spans s "
        "JOIN jobs j ON (j.tenant_id,j.id)=(s.tenant_id,s.job_id) "
        "WHERE s.tenant_id=%s AND s.trace_id=%s AND j.kind IN ('ask','research')"
    )
    params = [tenant_id, trace_id]
    if owner_id is not None:
        sql += " AND j.owner_id=%s"
        params.append(owner_id)
    rows = fetch_all(conn, sql + " LIMIT 2", tuple(params))
    return rows[0] if len(rows) == 1 else None


def matrix_runs(
    conn: Any,
    tenant_id: str,
    owner_id: str | None,
    *,
    dataset_id: str | None = None,
    eval_kind: str | None = None,
    scope: str | None = None,
    limit: int = 10,
) -> list[dict]:
    """读取多批次回归矩阵的近期批次列表（按时间正序排列）。"""
    clauses = [
        """
        SELECT r.run_id, r.created_at, r.eval_kind, r.dataset_id, r.dataset_version,
               r.scope, r.mode, r.profile_id, p.version_tag AS profile_version_tag,
               r.gate_passed, r.pass_rate, r.run_seq
        FROM eval_runs r
        LEFT JOIN eval_profiles p ON p.profile_id=r.profile_id
        WHERE r.tenant_id=%s
    """
    ]
    params: list[Any] = [tenant_id]
    if owner_id is not None:
        clauses.append("AND r.owner_id=%s")
        params.append(owner_id)
    if dataset_id is not None:
        clauses.append("AND r.dataset_id=%s")
        params.append(dataset_id)
    if eval_kind is not None:
        clauses.append("AND r.eval_kind=%s")
        params.append(eval_kind)
    if scope is not None:
        clauses.append("AND r.scope=%s")
        params.append(scope)
    clauses.append("ORDER BY r.created_at DESC, r.run_id DESC LIMIT %s")
    rows = fetch_all(conn, " ".join(clauses), (*params, limit))
    return list(reversed(rows))


def matrix_case_results(conn: Any, tenant_id: str, run_ids: list[str]) -> list[dict]:
    """批量读取指定批次集合的逐例判定摘要，供回归矩阵组装。"""
    if not run_ids:
        return []
    return fetch_all(
        conn,
        """
        SELECT run_id, case_id, canonical_case_id, name, suite, status, score,
               capability, difficulty, track, error_kind, metric_scores
        FROM eval_case_results
        WHERE tenant_id=%s AND run_id=ANY(%s)
        ORDER BY case_id, run_id
    """,
        (tenant_id, run_ids),
    )


def run_case_facets_rows(conn: Any, tenant_id: str, run_id: str) -> list[dict]:
    """读取单个批次的逐例分面与指标得分明细。"""
    return fetch_all(
        conn,
        """
        SELECT case_id, canonical_case_id, status, score, capability, difficulty,
               track, error_kind, metric_scores
        FROM eval_case_results
        WHERE tenant_id=%s AND run_id=%s
        ORDER BY case_id
    """,
        (tenant_id, run_id),
    )


def insert_report(conn: Any, tenant_id: str, owner_id: str, report: dict, rows: list[dict]) -> bool:
    """在调用者的事务中原子导入批次、逐例判定与数据集登记，拒绝覆盖或更换归属。"""
    if not fetch_one(
        conn, "SELECT id FROM users WHERE tenant_id=%s AND id=%s", (tenant_id, owner_id)
    ):
        raise ValueError("评测发起人不属于指定租户")
    existing_by_sha = fetch_one(
        conn,
        "SELECT run_id, owner_id FROM eval_runs WHERE tenant_id=%s AND report_sha256=%s",
        (tenant_id, report["report_sha256"]),
    )
    if existing_by_sha is not None:
        if existing_by_sha["owner_id"] != owner_id:
            raise ValueError("同一报告内容已经归属于其他发起人")
        report["run_id"] = existing_by_sha["run_id"]
        return False
    eval_kind = report.get("eval_kind", "agent")
    dataset_id = report["dataset_id"]
    dataset_version = report.get("dataset_version") or "v1"
    upsert_dataset(
        conn,
        {
            "dataset_id": dataset_id,
            "name": report["dataset_name"],
            "eval_kind": eval_kind,
            "version": dataset_version,
            "description": report.get("dataset_description") or "",
            "source": report["mode"],
            "suite": report.get("dataset_suite") or "",
            "status": report.get("dataset_status") or "frozen",
            "source_corpus_sha256": report.get("dataset_source_corpus_sha256") or "",
            "content_sha256": report.get("dataset_content_sha256") or "",
            "case_count": report.get("dataset_case_count")
            or (report["passed_cases"] + report["failed_cases"] + report["unassessable_cases"]),
            "cases": report.get("cases") or [],
            "metadata": report.get("dataset_metadata") or {},
            "schema_version": report["schema_version"],
        },
    )
    target = {
        "tenant_id": tenant_id,
        "owner_id": owner_id,
        **report,
        "eval_kind": eval_kind,
        "dataset_version": dataset_version,
        "scope": report.get("scope") or "full",
        "profile_id": report.get("profile_id"),
        "dataset_snapshot_id": report.get("dataset_snapshot_id"),
        "run_seq": report.get("run_seq"),
        "parent_run_id": report.get("parent_run_id"),
        "trigger_note": report.get("trigger_note"),
        "metric_schema_version": report.get("metric_schema_version"),
        "metrics": Jsonb(report["metrics"]),
        "judges": Jsonb(report["judges"]),
    }
    inserted = conn.execute(
        """
        INSERT INTO eval_runs(tenant_id,run_id,owner_id,created_at,mode,eval_kind,profile_id,git_sha,dataset_sha256,judges_sha256,
                              report_sha256,baseline_sha256,metrics,gate_passed,passed_cases,failed_cases,unassessable_cases,
                              dataset_id,dataset_version,scope,pass_rate,mean_score,latency_p50_ms,latency_p95_ms,total_tokens,judges,
                              dataset_snapshot_id,run_seq,parent_run_id,trigger_note,metric_schema_version)
        VALUES (%(tenant_id)s,%(run_id)s,%(owner_id)s,%(created_at)s,%(mode)s,%(eval_kind)s,%(profile_id)s,%(git_sha)s,%(dataset_sha256)s,
                %(judges_sha256)s,%(report_sha256)s,%(baseline_sha256)s,%(metrics)s,%(gate_passed)s,%(passed_cases)s,
                %(failed_cases)s,%(unassessable_cases)s,%(dataset_id)s,%(dataset_version)s,%(scope)s,%(pass_rate)s,%(mean_score)s,
                %(latency_p50_ms)s,%(latency_p95_ms)s,%(total_tokens)s,%(judges)s,
                %(dataset_snapshot_id)s,%(run_seq)s,%(parent_run_id)s,%(trigger_note)s,%(metric_schema_version)s)
        ON CONFLICT DO NOTHING RETURNING run_id
    """,
        target,
    ).fetchone()
    if inserted is None:
        existing_by_sha = fetch_one(
            conn,
            "SELECT run_id, owner_id FROM eval_runs WHERE tenant_id=%s AND report_sha256=%s",
            (tenant_id, report["report_sha256"]),
        )
        if existing_by_sha is not None:
            if existing_by_sha["owner_id"] != owner_id:
                raise ValueError("同一报告内容已经归属于其他发起人")
            report["run_id"] = existing_by_sha["run_id"]
            return False
        existing = get_run(conn, tenant_id, owner_id, run_id=report["run_id"])
        if existing is None or existing["report_sha256"] != report["report_sha256"]:
            raise ValueError("同一批次编号已经归属于其他发起人或对应不同内容")
        conn.execute(
            """
            UPDATE eval_runs SET dataset_id=COALESCE(dataset_id,%s),
                   dataset_version=CASE WHEN dataset_version='' THEN %s ELSE dataset_version END,
                   scope=CASE WHEN scope='' THEN %s ELSE scope END,
                   pass_rate=COALESCE(pass_rate,%s), mean_score=COALESCE(mean_score,%s),
                   latency_p50_ms=COALESCE(latency_p50_ms,%s), latency_p95_ms=COALESCE(latency_p95_ms,%s),
                   total_tokens=COALESCE(total_tokens,%s), judges=COALESCE(judges,%s),
                   metric_schema_version=COALESCE(metric_schema_version,%s)
            WHERE tenant_id=%s AND run_id=%s
        """,
            (
                report["dataset_id"],
                dataset_version,
                target["scope"],
                report["pass_rate"],
                report["mean_score"],
                report["latency_p50_ms"],
                report["latency_p95_ms"],
                report["total_tokens"],
                Jsonb(report["judges"]),
                report.get("metric_schema_version"),
                tenant_id,
                report["run_id"],
            ),
        )
        return False
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO eval_case_results(tenant_id,run_id,case_id,canonical_case_id,case_sha256,name,category,suite,
                                          status,score,hard_failure,trace_id,capability,difficulty,track,error_kind,
                                          metric_scores,expected,observed,steps_complete,verdicts)
            VALUES (%(tenant_id)s,%(run_id)s,%(case_id)s,%(canonical_case_id)s,%(case_sha256)s,%(name)s,%(category)s,
                    %(suite)s,%(status)s,%(score)s,%(hard_failure)s,%(trace_id)s,%(capability)s,%(difficulty)s,
                    %(track)s,%(error_kind)s,%(metric_scores)s,%(expected)s,%(observed)s,%(steps_complete)s,%(verdicts)s)
        """,
            (
                {
                    **row,
                    "tenant_id": tenant_id,
                    "run_id": report["run_id"],
                    "canonical_case_id": row.get("canonical_case_id") or row["case_id"],
                    "capability": row.get("capability") or "",
                    "difficulty": row.get("difficulty") or "",
                    "track": row.get("track") or "",
                    "error_kind": row.get("error_kind") or "",
                    "metric_scores": Jsonb(row.get("metric_scores") or {}),
                    "expected": Jsonb(row["expected"]),
                    "observed": Jsonb(row["observed"]) if row["observed"] is not None else None,
                    "verdicts": Jsonb(row["verdicts"]),
                }
                for row in rows
            ),
        )
    return True
