"""评测中心只读查询服务：数据集目录/原文、算法版本、基线、批次、用例与快照读取。"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any

from taozhi.application.common.pagination import decode_time_cursor, paginate_rows
from taozhi.application.evaluation import dataset_snapshots as snapshots
from taozhi.config import PROJECT_ROOT
from taozhi.domain import evaluation_metrics
from taozhi.domain.access import visible_owner_id
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.evaluation_comparison import pair_case_results
from taozhi.domain.evaluation_modes import REAL_EVAL_MODES
from taozhi.domain.roles import ROLE_LEVEL_BOSS


def require_eval_writer(p: Principal) -> None:
    """评测写入（登记配置、设基线、触发执行）只允许老板或系统管理员。"""
    if p.role_level < ROLE_LEVEL_BOSS:
        raise Denied("仅系统管理员或企业负责人可执行评测写入操作", "FORBIDDEN", 403)


def decorate_run(run: dict) -> dict:
    """补齐可比性标记与按口径定义的标准指标摘要。"""
    comparable_raw = run.pop("comparable_raw", None)
    run["comparable"] = comparable_raw != "false" and run.get("dataset_status") != "archived"
    summary = evaluation_metrics.extract(
        run.get("eval_kind"), run.get("scope"), run.get("metrics"), run
    )
    run["summary"] = summary
    run["metric_schema_version"] = run.get("metric_schema_version")
    return run


def require_run(store: Any, conn: Any, p: Principal, run_id: str) -> dict:
    """按可见范围读取批次，不存在时返回 404。

    Args:
        store: 评测数据端口。
        conn: 数据库连接。
        p: 当前主体。
        run_id: 批次编号。

    Returns:
        已补齐可比性标记与标准指标摘要的批次行。

    Raises:
        Denied: 批次不存在或不可见时抛出。
    """
    row = store.eval_run_repo.get_run(conn, p.tenant_id, visible_owner_id(p), run_id=run_id)
    if row is None:
        raise Denied("评测批次不存在", "NOT_FOUND", 404)
    return decorate_run(row)


def compare_pair(
    store: Any, conn: Any, tenant_id: str, current: dict, baseline: dict | None
) -> dict | None:
    """逐例配对比较；口径、执行方式或判定器版本不同则拒绝给出对比结论。"""
    if baseline is None:
        return None
    if (current["mode"], current["judges_sha256"]) != (baseline["mode"], baseline["judges_sha256"]):
        return None
    if current.get("scope") != baseline.get("scope"):
        return None
    if current.get("eval_kind") != baseline.get("eval_kind"):
        return None
    if current.get("dataset_version") != baseline.get("dataset_version"):
        return None
    return {
        "baseline_sha256": baseline["report_sha256"],
        **pair_case_results(
            store.eval_run_repo.comparison_rows(conn, tenant_id, current["run_id"]),
            store.eval_run_repo.comparison_rows(conn, tenant_id, baseline["run_id"]),
        ),
    }


def real_modes(metadata: dict | None) -> list[str]:
    """返回数据集可用于评测中心真实结果的执行方式（仅 live）。"""
    declared = (metadata or {}).get("modes") or list(REAL_EVAL_MODES)
    modes = [mode for mode in declared if mode in REAL_EVAL_MODES]
    return modes or list(REAL_EVAL_MODES)


def require_job(
    store: Any, p: Principal, conn: Any, job_id: str, *, for_update: bool = False
) -> dict:
    """读取当前主体有权查看的评测任务。

    Args:
        store: 评测数据端口。
        p: 当前主体。
        conn: 数据库连接。
        job_id: 任务编号。
        for_update: 是否在事务内对任务行加排他锁。

    Returns:
        评测任务行。

    Raises:
        Denied: 任务不存在、类型不符或无权查看时抛出。
    """
    job = store.job_repo.get_job(conn, p.tenant_id, job_id, for_update=for_update)
    if job is None or job["kind"] != "evaluation":
        raise Denied("评测任务不存在", "NOT_FOUND", 404)
    if job["owner_id"] != p.id and p.role_level < ROLE_LEVEL_BOSS:
        raise Denied()
    return job


def list_runs(
    store: Any,
    p: Principal,
    *,
    owner_id: str | None,
    eval_kind: str | None,
    mode: str | None,
    gate_passed: bool | None,
    dataset_id: str | None,
    dataset_version: str | None,
    profile_id: str | None,
    scope: str | None,
    algorithm_version: str | None,
    baseline_only: bool,
    cursor: str | None,
    limit: int,
) -> dict:
    """按可见范围筛选评测批次，返回游标分页。"""
    owner = visible_owner_id(p, owner_id)
    before = decode_time_cursor(cursor)
    with store.connection() as conn:
        rows = store.eval_run_repo.runs(
            conn,
            p.tenant_id,
            owner,
            eval_kind=eval_kind,
            mode=mode,
            gate=gate_passed,
            dataset_id=dataset_id,
            dataset_version=dataset_version,
            profile_id=profile_id,
            scope=scope,
            algorithm_version=algorithm_version,
            baseline_only=baseline_only,
            before=before,
            limit=limit + 1,
        )
    items = [decorate_run(row) for row in rows[:limit]]
    following = (
        f"{items[-1]['created_at'].isoformat()}|{items[-1]['run_id']}"
        if len(rows) > limit
        else None
    )
    return {"items": items, "next_cursor": following}


def list_datasets(
    store: Any,
    p: Principal,
    *,
    eval_kind: str | None = None,
    version: str | None = None,
    source_corpus_sha256: str | None = None,
    include_archived: bool = False,
) -> dict:
    """汇总当前账号可见范围内的数据集版本与批次指标。"""
    with store.connection() as conn:
        rows = store.eval_dataset_repo.datasets(
            conn,
            p.tenant_id,
            visible_owner_id(p),
            eval_kind=eval_kind,
            version=version,
            source_corpus_sha256=source_corpus_sha256,
            include_archived=include_archived,
        )
    for row in rows:
        row["execution_modes"] = real_modes(row.get("metadata"))
    return {"items": rows}


def get_dataset(
    store: Any,
    p: Principal,
    dataset_id: str,
    *,
    cursor: str | None,
    limit: int,
    suite: str | None = None,
) -> dict:
    """读取数据集版本详情与用例清单，用例按 offset 游标分页。"""
    with store.connection() as conn:
        row = store.eval_dataset_repo.dataset_detail(
            conn, p.tenant_id, visible_owner_id(p), dataset_id
        )
        if row is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        dc_rows = store.eval_dataset_repo.dataset_cases(conn, dataset_id)
    row["execution_modes"] = real_modes(row.get("metadata"))
    if suite:
        dc_rows = [
            item
            for item in dc_rows
            if item["suite"] == suite or (item.get("case_payload") or {}).get("suite") == suite
        ]
    payload = [item["case_payload"] for item in dc_rows]
    page, following = paginate_rows(payload, cursor=cursor, limit=limit)
    return {"dataset": row, "cases": page, "next_cursor": following, "total_cases": len(payload)}


def get_dataset_raw(store: Any, dataset_id: str) -> dict:
    """返回数据集登记的全部原始用例与文件摘要，用于链路透明展示与下载。"""
    with store.connection() as conn:
        row = store.eval_dataset_repo.dataset_row(conn, dataset_id)
        if row is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        dc_rows = store.eval_dataset_repo.dataset_cases(conn, dataset_id)
    row["execution_modes"] = real_modes(row.get("metadata"))
    cases = [item["case_payload"] for item in dc_rows]
    metadata = row.get("metadata") or {}
    return {"dataset": row, "files": metadata.get("files") or {}, "cases": cases}


def get_dataset_file(store: Any, dataset_id: str, relative: str) -> dict:
    """按登记清单读取数据集原始文件并校验 sha256，拒绝越目录或未登记路径。"""
    relative = (relative or "").strip()
    parts = Path(relative).parts
    if not relative or any(part in ("..", "") for part in parts) or Path(relative).is_absolute():
        raise Denied("数据集文件路径非法", "INVALID_PATH", 400)
    with store.connection() as conn:
        row = store.eval_dataset_repo.dataset_row(conn, dataset_id)
    if row is None:
        raise Denied("评测数据集不存在", "NOT_FOUND", 404)
    files = (row.get("metadata") or {}).get("files") or {}
    expected = files.get(relative)
    if not expected:
        raise Denied("文件不在数据集登记清单内", "NOT_FOUND", 404)
    base = (PROJECT_ROOT / "evals/datasets" / row["version"]).resolve()
    path = (base / relative).resolve()
    if base not in path.parents or not path.is_file():
        raise Denied("数据集文件不存在", "NOT_FOUND", 404)
    payload = path.read_bytes()
    digest = sha256(payload).hexdigest()
    if digest != expected:
        raise Denied("数据集文件摘要不一致，文件可能已被改动", "CORRUPT_DATASET", 409)
    return {"filename": path.name, "payload": payload, "sha256": digest}


def list_profiles(
    store: Any, p: Principal, *, eval_kind: str | None = None, dataset_version: str | None = None
) -> dict:
    """列出算法版本（技术栈 + 检索参数 + Prompt 快照）与关联批次聚合指标。"""
    with store.connection() as conn:
        rows = store.eval_profile_repo.profiles(
            conn,
            p.tenant_id,
            visible_owner_id(p),
            eval_kind=eval_kind,
            dataset_version=dataset_version,
        )
    return {"items": rows}


def list_baselines(
    store: Any,
    p: Principal,
    *,
    eval_kind: str | None = None,
    dataset_version: str | None = None,
    include_history: bool = True,
) -> dict:
    """列出 active 与历史基线（含原始基线），附带对应批次指标与算法版本。"""
    with store.connection() as conn:
        rows = store.eval_profile_repo.baselines(
            conn,
            p.tenant_id,
            eval_kind=eval_kind,
            dataset_version=dataset_version,
            include_history=include_history,
        )
    return {"items": rows}


def get_run(store: Any, p: Principal, run_id: str) -> dict:
    """读取批次详情：主指标、原始报告可用性与报告自带基线对比。"""
    with store.connection() as conn:
        current = require_run(store, conn, p, run_id)
        digest = current["baseline_sha256"]
        baseline = (
            store.eval_run_repo.get_run(
                conn,
                p.tenant_id,
                visible_owner_id(p),
                report_digest=digest,
            )
            if digest
            else None
        )
        comparison = compare_pair(
            store, conn, p.tenant_id, current, decorate_run(baseline) if baseline else None
        )
    snapshot = None
    if current.get("dataset_snapshot_id"):
        with store.connection() as conn:
            snapshot = store.eval_dataset_repo.dataset_snapshot_row(
                conn,
                p.tenant_id,
                current["dataset_snapshot_id"],
            )
    return {
        "run": current,
        "comparison": comparison,
        "metrics": current["metrics"],
        "metric_schema": evaluation_metrics.schema(current["eval_kind"], current["scope"]),
        "dataset_snapshot": snapshot,
    }


def get_run_report(store: Any, p: Principal, run_id: str) -> dict:
    """读取批次原始报告（JSON 字节），按登记摘要校验后返回。"""
    with store.connection() as conn:
        require_run(store, conn, p, run_id)
        recorded = store.eval_run_repo.run_report(conn, p.tenant_id, run_id)
    if recorded is None:
        raise Denied("该批次未保存原始报告", "NOT_FOUND", 404)
    payload = store.blob_store.open_blob(p.tenant_id, recorded["object_key"])
    if sha256(payload).hexdigest() != recorded["sha256"]:
        raise Denied("原始报告校验失败，可能已被篡改", "CORRUPT_REPORT", 409)
    return {
        "run_id": run_id,
        "payload": payload,
        "sha256": recorded["sha256"],
        "byte_size": recorded["byte_size"],
        "content_type": recorded["content_type"],
    }


def layers(store: Any, p: Principal, run_id: str) -> dict:
    """返回 RAG 分层指标（检索 / 对抗 / 行为 / 六项工程指标）；Agent 批次返回空集。"""
    with store.connection() as conn:
        run = require_run(store, conn, p, run_id)
    metrics = run["metrics"] or {}
    names = ("retrieval", "adversarial", "behavior", "six_metrics")
    return {
        "run_id": run_id,
        "eval_kind": run["eval_kind"],
        "layers": {name: metrics.get(name) for name in names if metrics.get(name) is not None},
    }


def list_cases(
    store: Any,
    p: Principal,
    run_id: str,
    *,
    status: str | None,
    suite: str | None,
    cursor: str | None,
    limit: int,
) -> dict:
    """按状态与用例分组读取批次逐例判定。"""
    with store.connection() as conn:
        require_run(store, conn, p, run_id)
        rows = store.eval_run_repo.cases(
            conn,
            p.tenant_id,
            run_id,
            status=status,
            suite=suite,
            after=cursor,
            limit=limit + 1,
        )
    items = rows[:limit]
    return {"items": items, "next_cursor": items[-1]["case_id"] if len(rows) > limit else None}


def get_case(store: Any, p: Principal, run_id: str, case_id: str) -> dict:
    """读取单个用例的判定详情、来源链路与快照用例原文。

    Args:
        store: 评测数据端口。
        p: 当前主体。
        run_id: 批次编号。
        case_id: 用例编号。

    Returns:
        含预期、观测、判定、trace 关联与数据集快照用例的详情。

    Raises:
        Denied: 批次或用例不存在时抛出。
    """
    with store.connection() as conn:
        current = require_run(store, conn, p, run_id)
        row = store.eval_run_repo.case_detail(conn, p.tenant_id, run_id, case_id)
        if row is None:
            raise Denied("评测用例不存在", "NOT_FOUND", 404)
        trace_id = row.pop("trace_id")
        link = (
            store.eval_run_repo.trace_link(conn, p.tenant_id, visible_owner_id(p), trace_id)
            if trace_id and current["mode"] == "live"
            else None
        )
        dataset_case = None
        dataset_case_sha256 = None
        if current.get("dataset_snapshot_id"):
            snapshot_cases = store.eval_dataset_repo.dataset_snapshot_cases(
                conn,
                p.tenant_id,
                current["dataset_snapshot_id"],
            )
            matched = snapshots.lookup_case(snapshot_cases, row["case_id"])
            if matched is not None:
                dataset_case = matched["case_payload"]
                dataset_case_sha256 = matched["case_sha256"]
    return {
        "expected": row.pop("expected"),
        "observed": row.pop("observed"),
        "verdicts": row.pop("verdicts"),
        "steps_complete": row.pop("steps_complete"),
        "case": row,
        "trace_link": link,
        "dataset_case": dataset_case,
        "dataset_case_sha256": dataset_case_sha256,
    }


def get_run_snapshot(
    store: Any, p: Principal, run_id: str, *, cursor: str | None, limit: int
) -> dict:
    """读取批次对应的数据集内容快照（元信息与原始用例分页）。"""
    with store.connection() as conn:
        current = require_run(store, conn, p, run_id)
        snapshot_id = current.get("dataset_snapshot_id")
        if not snapshot_id:
            raise Denied("该批次没有数据集内容快照", "NOT_FOUND", 404)
        snapshot = store.eval_dataset_repo.dataset_snapshot_row(conn, p.tenant_id, snapshot_id)
        cases = store.eval_dataset_repo.dataset_snapshot_cases(conn, p.tenant_id, snapshot_id)
    page, following = paginate_rows(cases, cursor=cursor, limit=limit)
    return {"snapshot": snapshot, "items": page, "next_cursor": following, "total": len(cases)}


def list_audit_logs(
    store: Any, p: Principal, *, action: str | None, cursor: str | None, limit: int
) -> dict:
    """读取评测写入审计留痕（登记数据集/配置、触发、设基线）。"""
    require_eval_writer(p)
    before = decode_time_cursor(cursor)
    with store.connection() as conn:
        rows = store.eval_profile_repo.audit_logs(
            conn,
            p.tenant_id,
            action=action,
            before=before,
            limit=limit + 1,
        )
    items = rows[:limit]
    following = (
        f"{items[-1]['created_at'].isoformat()}|{items[-1]['audit_id']}"
        if len(rows) > limit
        else None
    )
    return {"items": items, "next_cursor": following}


def job_status(store: Any, p: Principal, job_id: str) -> dict:
    """读取评测任务状态、阶段进度与终态结果。"""
    with store.connection() as conn:
        job = require_job(store, p, conn, job_id)
    return {
        "job_id": job["id"],
        "state": job["state"],
        "stage": job["stage"],
        "progress": job["progress"],
        "result": job["result"],
        "error": job["error"],
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
    }


def catalog() -> dict:
    """返回指标目录：按评测类型与口径定义唯一指标集合，供界面统一渲染。"""
    return evaluation_metrics.catalog()
