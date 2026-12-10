"""评测中心：数据集版本、算法版本、基线、原始报告、指标趋势与评测任务。"""
from __future__ import annotations


from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from taozhi.application.common.pagination import decode_time_cursor
from taozhi.domain.access import visible_owner_id
from taozhi.domain.entities import Principal
from taozhi.config import ROOT
from taozhi.domain import evaluation_metrics
from taozhi.domain.errors import Denied
from taozhi.domain.evaluation_comparison import pair_case_results
from taozhi.domain.evaluation_modes import REAL_EVAL_MODES
from taozhi.domain.roles import ROLE_LEVEL_BOSS
from taozhi.application.evaluation import dataset_snapshots as snapshots

REPORT_MAX_BYTES = 20 * 1024 * 1024


def _require_eval_writer(store: Any, p: Principal) -> None:
    """评测写入（登记配置、设基线、触发执行）只允许老板或系统管理员。"""
    if p.role_level < ROLE_LEVEL_BOSS:
        raise Denied("仅系统管理员或企业负责人可执行评测写入操作", "FORBIDDEN", 403)


def _require_run(store: Any, conn, p: Principal, run_id: str) -> dict:
    """按可见范围读取批次，不存在时返回 404。

    Args:
        conn: 数据库连接。
        p: 当前主体。
        run_id: 批次编号。

    Returns:
        已补齐可比性标记与标准指标摘要的批次行。

    Raises:
        Denied: 批次不存在或不可见时抛出。
    """
    row = store.evaluation_repo.get_run(conn, p.tenant_id, visible_owner_id(p), run_id=run_id)
    if row is None:
        raise Denied("评测批次不存在", "NOT_FOUND", 404)
    return _decorate(store, row)


def _decorate(store: Any, run: dict) -> dict:
    """补齐可比性标记与按口径定义的标准指标摘要。"""
    comparable_raw = run.pop("comparable_raw", None)
    run["comparable"] = (
        comparable_raw != "false"
        and not run.get("dataset_archived")
        and run.get("dataset_status") != "archived"
    )
    summary = evaluation_metrics.extract(run.get("eval_kind"), run.get("scope"),
                                         run.get("metrics"), run)
    run["summary"] = summary
    run["metric_schema_version"] = run.get("metric_schema_version")
    return run


def _compare(store: Any, conn, tenant_id: str, current: dict, baseline: dict | None) -> dict | None:
    """逐例配对比较；口径、执行方式或判定器版本不同则拒绝给出对比结论。"""
    if baseline is None:
        return None
    if (current["mode"], current["judges_sha256"]) != (baseline["mode"], baseline["judges_sha256"]):
        return None
    if current.get("scope") != baseline.get("scope"):
        return None
    return {
        "baseline_sha256": baseline["report_sha256"],
        **pair_case_results(store.evaluation_repo.comparison_rows(conn, tenant_id, current["run_id"]),
                            store.evaluation_repo.comparison_rows(conn, tenant_id, baseline["run_id"])),
    }


def list_runs(store: Any, p: Principal, *, owner_id: str | None, eval_kind: str | None, mode: str | None,
              gate_passed: bool | None, dataset_id: str | None, dataset_version: str | None,
              profile_id: str | None, scope: str | None, algorithm_version: str | None,
              baseline_only: bool, cursor: str | None, limit: int) -> dict:
    """按可见范围筛选评测批次，返回游标分页。"""
    owner = visible_owner_id(p, owner_id)
    before = decode_time_cursor(cursor)
    with store.connection() as conn:
        rows = store.evaluation_repo.runs(conn, p.tenant_id, owner, eval_kind=eval_kind, mode=mode, gate=gate_passed,
                                    dataset_id=dataset_id, dataset_version=dataset_version,
                                    profile_id=profile_id, scope=scope,
                                    algorithm_version=algorithm_version, baseline_only=baseline_only,
                                    before=before, limit=limit + 1)
    items = [_decorate(store, row) for row in rows[:limit]]
    following = f"{items[-1]['created_at'].isoformat()}|{items[-1]['run_id']}" if len(rows) > limit else None
    return {"items": items, "next_cursor": following}


def real_modes(store: Any, metadata: dict | None) -> list[str]:
    """返回数据集可用于评测中心真实结果的执行方式（仅 live）。"""
    declared = (metadata or {}).get("modes") or list(REAL_EVAL_MODES)
    modes = [mode for mode in declared if mode in REAL_EVAL_MODES]
    return modes or list(REAL_EVAL_MODES)


def list_datasets(store: Any, p: Principal, *, eval_kind: str | None = None, version: str | None = None,
                  source_corpus_sha256: str | None = None, include_archived: bool = False) -> dict:
    """汇总当前账号可见范围内的数据集版本与批次指标。"""
    with store.connection() as conn:
        rows = store.evaluation_repo.datasets(
            conn, p.tenant_id, visible_owner_id(p), eval_kind=eval_kind,
            version=version, source_corpus_sha256=source_corpus_sha256,
            include_archived=include_archived,
        )
    for row in rows:
        row["execution_modes"] = real_modes(store, row.get("metadata"))
    return {"items": rows}


def get_dataset(store: Any, p: Principal, dataset_id: str, *, cursor: str | None, limit: int,
                suite: str | None = None) -> dict:
    """读取数据集版本详情与用例清单，用例按 offset 游标分页。"""
    with store.connection() as conn:
        row = store.evaluation_repo.dataset_detail(conn, p.tenant_id, visible_owner_id(p), dataset_id)
        if row is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        dc_rows = store.evaluation_repo.dataset_cases(conn, dataset_id)
    row["execution_modes"] = real_modes(store, row.get("metadata"))
    cases_payload = row.pop("cases_payload") or []
    if dc_rows:
        if suite:
            dc_rows = [
                item for item in dc_rows
                if item["suite"] == suite or (item.get("case_payload") or {}).get("suite") == suite
            ]
        payload = [item["case_payload"] for item in dc_rows]
    else:
        payload = cases_payload
        if suite:
            payload = [case for case in payload if (case.get("suite") or "") == suite]
    offset = int(cursor) if cursor else 0
    page = payload[offset:offset + limit]
    following = str(offset + limit) if offset + limit < len(payload) else None
    return {"dataset": row, "cases": page, "next_cursor": following, "total_cases": len(payload)}


def update_dataset_status(store: Any, p: Principal, dataset_id: str, status: str, note: str = "") -> dict:
    """更新数据集生命周期状态（draft/frozen/archived），受批次引用与归档单向性约束。"""
    _require_eval_writer(store, p)
    with store.connection() as conn:
        existing = store.evaluation_repo.dataset_row(conn, dataset_id)
        if existing is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        store.evaluation_repo.dataset_row_lock(conn, dataset_id)
        existing = store.evaluation_repo.dataset_row(conn, dataset_id)
        current_status = existing.get("status") or ("archived" if existing.get("archived") else "frozen")
        if current_status == "archived" and status != "archived":
            raise Denied("已归档数据集不可恢复为非归档状态", "CONFLICT", 409)
        if current_status == "frozen" and status == "draft":
            if store.evaluation_repo.dataset_run_count(conn, dataset_id) > 0:
                raise Denied("已有评测批次引用该数据集，不可退回草稿状态", "CONFLICT", 409)
        if current_status != status:
            store.evaluation_repo.update_dataset_status(conn, dataset_id, status)
            store.evaluation_repo.insert_audit_log(
                conn, p.tenant_id, p.id, "update_dataset_status", dataset_id,
                {"from_status": current_status, "to_status": status, "note": note or ""},
            )
        detail = store.evaluation_repo.dataset_detail(conn, p.tenant_id, visible_owner_id(p), dataset_id)
    detail.pop("cases_payload", None)
    detail["execution_modes"] = real_modes(store, detail.get("metadata"))
    return detail


def _load_cases_for_diff(conn: Any, repo: Any, dataset_row: dict) -> dict[str, dict]:
    """加载数据集规范化用例并按 canonical_case_id/case_id 建立索引。"""
    dc_rows = repo.dataset_cases(conn, dataset_row["dataset_id"])
    items: list[dict] = []
    if dc_rows:
        for dc in dc_rows:
            cid = dc["case_id"]
            canonical = dc.get("canonical_case_id") or cid
            items.append({
                "case_id": cid,
                "canonical_case_id": canonical,
                "suite": dc.get("suite") or dataset_row.get("suite") or "",
                "capability": dc.get("capability") or "",
                "category": dc.get("category") or "",
                "difficulty": dc.get("difficulty") or "",
                "track": dc.get("track") or "",
                "case_sha256": dc["case_sha256"],
            })
    else:
        for case in dataset_row.get("cases_payload") or []:
            cid = str(case.get("case_id") or case.get("id") or "")
            if not cid:
                continue
            canonical = str(case.get("canonical_case_id") or cid)
            items.append({
                "case_id": cid,
                "canonical_case_id": canonical,
                "suite": str(case.get("suite") or dataset_row.get("suite") or ""),
                "capability": str(case.get("capability") or ""),
                "category": str(case.get("category") or ""),
                "difficulty": str(case.get("difficulty") or ""),
                "track": str(case.get("track") or ""),
                "case_sha256": snapshots.case_sha256(case),
            })
    indexed: dict[str, dict] = {}
    for item in items:
        key = item["canonical_case_id"] or item["case_id"]
        if key in indexed:
            key = f"{item['suite']}:{item['case_id']}"
        indexed[key] = item
    return indexed


def dataset_diff(store: Any, p: Principal, *, base_dataset_id: str, target_dataset_id: str) -> dict:
    """比较两个数据集版本的用例增删改差异，按规范化用例编号配对。"""
    with store.connection() as conn:
        base_row = store.evaluation_repo.dataset_row(conn, base_dataset_id)
        target_row = store.evaluation_repo.dataset_row(conn, target_dataset_id)
        if base_row is None or target_row is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        base_map = _load_cases_for_diff(conn, store.evaluation_repo, base_row)
        target_map = _load_cases_for_diff(conn, store.evaluation_repo, target_row)
    added: list[dict] = []
    removed: list[dict] = []
    modified: list[dict] = []
    unchanged_count = 0
    for key in sorted(set(base_map) | set(target_map)):
        base_item = base_map.get(key)
        target_item = target_map.get(key)
        if base_item is None and target_item is not None:
            added.append({
                "case_id": target_item["case_id"],
                "canonical_case_id": target_item["canonical_case_id"],
                "suite": target_item["suite"],
                "capability": target_item["capability"],
                "category": target_item["category"],
                "difficulty": target_item["difficulty"],
                "track": target_item["track"],
                "base_sha256": None,
                "target_sha256": target_item["case_sha256"],
            })
        elif target_item is None and base_item is not None:
            removed.append({
                "case_id": base_item["case_id"],
                "canonical_case_id": base_item["canonical_case_id"],
                "suite": base_item["suite"],
                "capability": base_item["capability"],
                "category": base_item["category"],
                "difficulty": base_item["difficulty"],
                "track": base_item["track"],
                "base_sha256": base_item["case_sha256"],
                "target_sha256": None,
            })
        elif base_item is not None and target_item is not None:
            if base_item["case_sha256"] != target_item["case_sha256"]:
                modified.append({
                    "case_id": target_item["case_id"],
                    "canonical_case_id": target_item["canonical_case_id"],
                    "suite": target_item["suite"],
                    "capability": target_item["capability"],
                    "category": target_item["category"],
                    "difficulty": target_item["difficulty"],
                    "track": target_item["track"],
                    "base_sha256": base_item["case_sha256"],
                    "target_sha256": target_item["case_sha256"],
                })
            else:
                unchanged_count += 1
    return {
        "base_dataset_id": base_dataset_id,
        "target_dataset_id": target_dataset_id,
        "added": added,
        "removed": removed,
        "modified": modified,
        "unchanged_count": unchanged_count,
    }


def list_profiles(store: Any, p: Principal, *, eval_kind: str | None = None, dataset_version: str | None = None) -> dict:
    """列出算法版本（技术栈 + 检索参数 + Prompt 快照）与关联批次聚合指标。"""
    with store.connection() as conn:
        rows = store.evaluation_repo.profiles(conn, p.tenant_id, visible_owner_id(p), eval_kind=eval_kind,
                                        dataset_version=dataset_version)
    return {"items": rows}


def create_profile(store: Any, p: Principal, payload: dict) -> dict:
    """登记算法版本：同摘要自动复用已有版本号，显式版本标签重复则冲突。"""
    _require_eval_writer(store, p)
    with store.connection() as conn:
        try:
            return store.evaluation_repo.insert_profile(conn, p.tenant_id, p.id, payload)
        except ValueError as exc:
            raise Denied(str(exc), "CONFLICT", 409) from exc


def list_baselines(store: Any, p: Principal, *, eval_kind: str | None = None, dataset_version: str | None = None,
                   include_history: bool = True) -> dict:
    """列出 active 与历史基线（含原始基线），附带对应批次指标与算法版本。"""
    with store.connection() as conn:
        rows = store.evaluation_repo.baselines(conn, p.tenant_id, eval_kind=eval_kind,
                                         dataset_version=dataset_version, include_history=include_history)
    return {"items": rows}


def set_baseline(store: Any, p: Principal, run_id: str, note: str) -> dict:
    """把指定批次设为该数据集版本 + 口径 + 方式的 active 基线，旧基线保留历史。"""
    _require_eval_writer(store, p)
    with store.connection() as conn:
        run = _require_run(store, conn, p, run_id)
        if not run["dataset_id"]:
            raise Denied("批次未关联数据集，无法设为基线", "INVALID_BASELINE", 422)
        return store.evaluation_repo.set_baseline(conn, p.tenant_id, p.id, run=run, note=note)


def get_run(store: Any, p: Principal, run_id: str) -> dict:
    """读取批次详情：主指标、原始报告可用性与报告自带基线对比。"""
    with store.connection() as conn:
        current = _require_run(store, conn, p, run_id)
        digest = current["baseline_sha256"]
        baseline = store.evaluation_repo.get_run(conn, p.tenant_id, visible_owner_id(p),
                                           report_digest=digest) if digest else None
        comparison = _compare(store, conn, p.tenant_id, current, _decorate(store, baseline) if baseline else None)
    snapshot = None
    if current.get("dataset_snapshot_id"):
        with store.connection() as conn:
            snapshot = snapshots.snapshot_row(store.evaluation_repo, conn, p.tenant_id, current["dataset_snapshot_id"])
    return {
        "run": current,
        "comparison": comparison,
        "metrics": current["metrics"],
        "metric_schema": evaluation_metrics.schema(current["eval_kind"], current["scope"]),
        "dataset_snapshot": snapshot,
    }


def store_report(store: Any, conn, tenant_id: str, run_id: str, *, eval_kind: str, dataset_id: str | None,
                 payload: bytes) -> bool:
    """把原始报告写入对象存储并登记校验摘要；重复写入内容不一致时拒绝。

    对象键按租户、评测类型、数据集与批次隔离，同一批次报告内容不可覆盖。
    """
    if len(payload) > REPORT_MAX_BYTES:
        raise ValueError("原始报告超过单份大小上限，拒绝入库")
    key = (f"evaluations/{eval_kind}/{dataset_id or 'unknown'}/{run_id}/report.json")
    digest = sha256(payload).hexdigest()
    store.blob_store.put_blob(tenant_id, key, payload)
    return store.evaluation_repo.insert_run_report(conn, tenant_id, run_id, object_key=key, digest=digest,
                                             byte_size=len(payload))


def get_run_report(store: Any, p: Principal, run_id: str) -> dict:
    """读取批次原始报告（JSON 字节），按登记摘要校验后返回。"""
    with store.connection() as conn:
        _require_run(store, conn, p, run_id)
        recorded = store.evaluation_repo.run_report(conn, p.tenant_id, run_id)
    if recorded is None:
        raise Denied("该批次未保存原始报告", "NOT_FOUND", 404)
    payload = store.blob_store.open_blob(p.tenant_id, recorded["object_key"])
    if sha256(payload).hexdigest() != recorded["sha256"]:
        raise Denied("原始报告校验失败，可能已被篡改", "CORRUPT_REPORT", 409)
    return {"run_id": run_id, "payload": payload, "sha256": recorded["sha256"],
            "byte_size": recorded["byte_size"], "content_type": recorded["content_type"]}


def trends(store: Any, p: Principal, *, eval_kind: str | None, dataset_version: str | None, scope: str | None,
           mode: str | None, limit: int) -> dict:
    """返回批次主指标时间序列、active 基线摘要与相对基线的差值。"""
    with store.connection() as conn:
        rows = [_decorate(store, row) for row in store.evaluation_repo.trend_runs(
            conn, p.tenant_id, visible_owner_id(p), eval_kind=eval_kind,
            dataset_version=dataset_version, scope=scope, mode=mode, limit=limit)]
        latest = rows[-1] if rows else None
        resolved_version = dataset_version or (latest or {}).get("dataset_version")
        resolved_scope = scope or (latest or {}).get("scope")
        resolved_mode = mode or (latest or {}).get("mode")
        baseline = None
        if eval_kind and resolved_version and resolved_scope and resolved_mode:
            baseline = store.evaluation_repo.active_baseline(
                conn, p.tenant_id, eval_kind=eval_kind, dataset_version=resolved_version,
                scope=resolved_scope, mode=resolved_mode)
    baseline_rate = baseline["pass_rate"] if baseline else None
    items = []
    for row in rows:
        delta = None
        if baseline_rate is not None and row["pass_rate"] is not None:
            delta = round(row["pass_rate"] - baseline_rate, 4)
        summary = evaluation_metrics.extract(
            eval_kind, row.get("scope") or resolved_scope, row.get("metrics"), row)
        run_schema = row.get("metric_schema_version")
        schema_compatible = (
            run_schema == evaluation_metrics.SCHEMA_VERSION
            if run_schema is not None
            else False
        )
        items.append({
            "summary": summary,
            "run_id": row["run_id"], "created_at": row["created_at"], "mode": row["mode"],
            "scope": row["scope"], "dataset_version": row["dataset_version"],
            "algorithm_version": row["profile_version_tag"], "gate_passed": row["gate_passed"],
            "pass_rate": row["pass_rate"], "mean_score": row["mean_score"],
            "latency_p50_ms": row["latency_p50_ms"], "latency_p95_ms": row["latency_p95_ms"],
            "total_tokens": row["total_tokens"], "is_baseline": row["is_baseline"],
            "comparable": row["comparable"], "pass_rate_delta": delta,
            "metric_schema_version": run_schema,
            "schema_compatible": schema_compatible,
        })
    rates = [row["pass_rate"] for row in rows if row["pass_rate"] is not None]
    return {
        "metric_schema": evaluation_metrics.schema(eval_kind, resolved_scope) if eval_kind else None,
        "dataset_version": resolved_version, "scope": resolved_scope, "mode": resolved_mode,
        "items": items,
        "aggregate": {
            "batches": len(items),
            "avg_pass_rate": round(sum(rates) / len(rates), 4) if rates else None,
            "best_pass_rate": max(rates) if rates else None,
            "latest_pass_rate": rates[-1] if rates else None,
        },
        "baseline": None if baseline is None else {
            "baseline_id": baseline["baseline_id"], "run_id": baseline["run_id"], "note": baseline["note"],
            "created_at": baseline["baseline_created_at"], "pass_rate": baseline["pass_rate"],
            "gate_passed": baseline["gate_passed"], "report_sha256": baseline["report_sha256"],
        },
    }


def layers(store: Any, p: Principal, run_id: str) -> dict:
    """返回 RAG 分层指标（检索 / 对抗 / 行为 / 六项工程指标）；Agent 批次返回空集。"""
    with store.connection() as conn:
        run = _require_run(store, conn, p, run_id)
    metrics = run["metrics"] or {}
    names = ("retrieval", "adversarial", "behavior", "six_metrics")
    return {"run_id": run_id, "eval_kind": run["eval_kind"],
            "layers": {name: metrics.get(name) for name in names if metrics.get(name) is not None}}


def compare(store: Any, p: Principal, run_id: str, baseline_id: str) -> dict:
    """按逐例配对比较两个批次，口径或判定器不一致时明确拒绝。"""
    with store.connection() as conn:
        current = _require_run(store, conn, p, run_id)
        baseline = _require_run(store, conn, p, baseline_id)
        if run_id == baseline_id:
            raise Denied("请选择另一个评测批次作为基线", "INVALID_BASELINE", 422)
        comparison = _compare(store, conn, p.tenant_id, current, baseline)
        if comparison is None:
            raise Denied("数据集版本、口径、执行方式和判定器版本必须一致", "INCOMPATIBLE_BASELINE", 422)
        return comparison


def list_cases(store: Any, p: Principal, run_id: str, *, status: str | None, suite: str | None,
               cursor: str | None, limit: int) -> dict:
    """按状态与用例分组读取批次逐例判定。"""
    with store.connection() as conn:
        _require_run(store, conn, p, run_id)
        rows = store.evaluation_repo.cases(conn, p.tenant_id, run_id, status=status, suite=suite,
                                     after=cursor, limit=limit + 1)
    items = rows[:limit]
    return {"items": items, "next_cursor": items[-1]["case_id"] if len(rows) > limit else None}


def get_case(store: Any, p: Principal, run_id: str, case_id: str) -> dict:
    """读取单个用例的判定详情、来源链路与快照用例原文。

    Args:
        p: 当前主体。
        run_id: 批次编号。
        case_id: 用例编号。

    Returns:
        含预期、观测、判定、trace 关联与数据集快照用例的详情。

    Raises:
        Denied: 批次或用例不存在时抛出。
    """
    with store.connection() as conn:
        current = _require_run(store, conn, p, run_id)
        row = store.evaluation_repo.case_detail(conn, p.tenant_id, run_id, case_id)
        if row is None:
            raise Denied("评测用例不存在", "NOT_FOUND", 404)
        trace_id = row.pop("trace_id")
        link = (store.evaluation_repo.trace_link(conn, p.tenant_id, visible_owner_id(p), trace_id)
                if trace_id and current["mode"] == "live" else None)
        dataset_case = None
        dataset_case_sha256 = None
        if current.get("dataset_snapshot_id"):
            snapshot_cases = snapshots.snapshot_cases(
                store.evaluation_repo,
                conn, p.tenant_id, current["dataset_snapshot_id"])
            matched = snapshots.lookup_case(snapshot_cases, row["case_id"])
            if matched is not None:
                dataset_case = matched["case_payload"]
                dataset_case_sha256 = matched["case_sha256"]
    return {"expected": row.pop("expected"), "observed": row.pop("observed"),
            "verdicts": row.pop("verdicts"), "steps_complete": row.pop("steps_complete"),
            "case": row, "trace_link": link, "dataset_case": dataset_case,
            "dataset_case_sha256": dataset_case_sha256}


def list_audit_logs(store: Any, p: Principal, *, action: str | None, cursor: str | None, limit: int) -> dict:
    """读取评测写入审计留痕（登记数据集/配置、触发、设基线）。"""
    _require_eval_writer(store, p)
    before = decode_time_cursor(cursor)
    with store.connection() as conn:
        rows = store.evaluation_repo.audit_logs(conn, p.tenant_id, action=action, before=before, limit=limit + 1)
    items = rows[:limit]
    following = f"{items[-1]['created_at'].isoformat()}|{items[-1]['audit_id']}" if len(rows) > limit else None
    return {"items": items, "next_cursor": following}


def _trigger_fingerprint(payload: dict, dataset_version: str) -> str:
    """计算触发参数的语义摘要（不含运行序号与快照编号），用于幂等校验。"""
    semantic = {
        "eval_kind": payload["eval_kind"],
        "dataset_id": payload["dataset_id"],
        "dataset_version": dataset_version,
        "scope": payload["scope"],
        "mode": payload["mode"],
        "profile_id": payload.get("profile_id") or "",
        "note": payload.get("note") or "",
        "mark_baseline": bool(payload.get("mark_baseline")),
        "repeat": int(payload.get("repeat") or 1),
        "parent_run_id": payload.get("parent_run_id") or "",
    }
    raw = json.dumps(semantic, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(raw).hexdigest()


def _replay_trigger_if_exists(store: Any, conn: Any, p: Principal, resolved_key: str | None,
                              fingerprint: str) -> dict | None:
    """检查幂等键对应的历史触发任务；内容一致则重放回执，冲突则拒绝。"""
    if not resolved_key:
        return None
    existing = store.job_repo.find_job_by_idempotency_key(conn, p.tenant_id, p.id, resolved_key)
    if existing is None:
        return None
    existing_fp = (existing.get("payload") or {}).get("trigger_fingerprint")
    if existing.get("kind") != "evaluation" or existing_fp != fingerprint:
        raise Denied("重复提交标识对应不同内容", "IDEMPOTENCY_CONFLICT", 409)
    return {"job_id": existing["id"], "audit_id": "", "status": existing["state"], "replayed": True}


def trigger(store: Any, p: Principal, payload: dict, *, idempotency_key: str | None = None) -> dict:
    """校验数据集版本与算法版本后创建 evaluation 任务，由 Worker 真实执行。"""
    _require_eval_writer(store, p)
    with store.connection() as conn:
        dataset = store.evaluation_repo.dataset_row(conn, payload["dataset_id"])
        if dataset is None or dataset["archived"] or dataset.get("status") == "archived":
            raise Denied("所选评测数据集不存在或已归档", "NOT_FOUND", 404)
        if dataset.get("status", "frozen") != "frozen":
            raise Denied("评测数据集尚未冻结，仅已冻结数据集可用于触发评测", "DATASET_NOT_FROZEN", 422)
        if dataset["eval_kind"] != payload["eval_kind"]:
            raise Denied("评测类型与数据集不一致", "INVALID_EVAL_KIND", 422)
        metadata = dataset.get("metadata") or {}
        allowed_scopes = metadata.get("scopes") or ["full"]
        if payload["scope"] not in allowed_scopes:
            raise Denied(f"该数据集支持的口径为 {'、'.join(allowed_scopes)}", "INVALID_SCOPE", 422)
        allowed_modes = real_modes(store, metadata)
        if payload["mode"] not in allowed_modes:
            raise Denied("评测中心只接收真实执行（live）结果，合成/回放结果不进入评测中心",
                         "REAL_MODE_ONLY", 422)
        if payload.get("profile_id"):
            profile = store.evaluation_repo.profile_by_id(conn, p.tenant_id, payload["profile_id"])
            if profile is None or profile["eval_kind"] != payload["eval_kind"]:
                raise Denied("所选算法版本不存在或类型不匹配", "NOT_FOUND", 404)
        resolved_key = (idempotency_key or "").strip() or (payload.get("idempotency_key") or "").strip() or None
        fingerprint = _trigger_fingerprint(payload, dataset["version"])
        replayed = _replay_trigger_if_exists(store, conn, p, resolved_key, fingerprint)
        if replayed is not None:
            return replayed
        store.evaluation_repo.dataset_row_lock(conn, dataset["dataset_id"])
        replayed = _replay_trigger_if_exists(store, conn, p, resolved_key, fingerprint)
        if replayed is not None:
            return replayed
        if store.job_repo.has_active_kind(conn, p.tenant_id, "evaluation"):
            raise Denied("已有评测任务在排队或执行，请稍后再发起", "CONFLICT", 409)
        snapshot = snapshots.ensure_snapshot(
            store.evaluation_repo,
            conn, p.tenant_id, payload["eval_kind"], dataset["version"],
            dataset["dataset_id"], p.id)
        run_seq = store.evaluation_repo.next_run_seq(
            conn, p.tenant_id, dataset["dataset_id"], payload["eval_kind"],
            payload["scope"], payload["mode"])
        job_payload = {
            "eval_kind": payload["eval_kind"], "dataset_id": dataset["dataset_id"],
            "dataset_version": dataset["version"], "scope": payload["scope"], "mode": payload["mode"],
            "profile_id": payload.get("profile_id") or "", "note": payload.get("note") or "",
            "mark_baseline": bool(payload.get("mark_baseline")),
            "repeat": int(payload.get("repeat") or 1),
            "dataset_snapshot_id": snapshot["snapshot_id"], "run_seq": run_seq,
            "parent_run_id": payload.get("parent_run_id") or "",
            "trigger_note": payload.get("note") or "",
            "trigger_fingerprint": fingerprint,
        }
        job = store.job_repo.create_job(conn, p, "evaluation", p.root, job_payload, question="", level=1, key=resolved_key)
        audit_id = store.evaluation_repo.insert_audit_log(
            conn, p.tenant_id, p.id, "trigger_run", job["id"],
            {"eval_kind": payload["eval_kind"], "dataset_id": dataset["dataset_id"],
             "dataset_version": dataset["version"], "scope": payload["scope"], "mode": payload["mode"],
             "profile_id": payload.get("profile_id") or "", "note": payload.get("note") or "",
             "repeat": int(payload.get("repeat") or 1),
             "dataset_snapshot_id": snapshot["snapshot_id"], "run_seq": run_seq,
             "parent_run_id": payload.get("parent_run_id") or ""},
        )
    return {"job_id": job["id"], "audit_id": audit_id, "status": job["state"], "replayed": False}


def _require_job(store: Any, p: Principal, conn, job_id: str) -> dict:
    """读取当前主体有权查看的评测任务。

    Args:
        p: 当前主体。
        conn: 数据库连接。
        job_id: 任务编号。

    Returns:
        评测任务行。

    Raises:
        Denied: 任务不存在、类型不符或无权查看时抛出。
    """
    job = store.job_repo.get_job(conn, p.tenant_id, job_id)
    if job is None or job["kind"] != "evaluation":
        raise Denied("评测任务不存在", "NOT_FOUND", 404)
    if job["owner_id"] != p.id and p.role_level < ROLE_LEVEL_BOSS:
        raise Denied()
    return job


def job_status(store: Any, p: Principal, job_id: str) -> dict:
    """读取评测任务状态、阶段进度与终态结果。"""
    with store.connection() as conn:
        job = _require_job(store, p, conn, job_id)
    return {"job_id": job["id"], "state": job["state"], "stage": job["stage"], "progress": job["progress"],
            "result": job["result"], "error": job["error"], "created_at": job["created_at"],
            "started_at": job["started_at"], "finished_at": job["finished_at"]}


def cancel_job(store: Any, p: Principal, job_id: str) -> dict:
    """请求取消排队或执行中的评测任务；执行中由 Worker 终止评测子进程。"""
    with store.connection() as conn:
        job = _require_job(store, p, conn, job_id)
        if job["state"] not in ("queued", "running"):
            raise Denied("评测任务已经结束", "CONFLICT", 409)
        store.job_repo.mark_job_cancelled(conn, job_id)
    return {"message": "已请求取消"}


def catalog(store: Any, p: Principal) -> dict:
    """返回指标目录：按评测类型与口径定义唯一指标集合，供界面统一渲染。"""
    return evaluation_metrics.catalog()


def get_dataset_raw(store: Any, p: Principal, dataset_id: str) -> dict:
    """返回数据集登记的全部原始用例与文件摘要，用于链路透明展示与下载。"""
    with store.connection() as conn:
        row = store.evaluation_repo.dataset_row(conn, dataset_id)
        if row is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        dc_rows = store.evaluation_repo.dataset_cases(conn, dataset_id)
    row["execution_modes"] = real_modes(store, row.get("metadata"))
    cases_payload = row.pop("cases_payload") or []
    cases = [item["case_payload"] for item in dc_rows] if dc_rows else cases_payload
    metadata = row.get("metadata") or {}
    return {"dataset": row, "files": metadata.get("files") or {}, "cases": cases}


def get_dataset_file(store: Any, p: Principal, dataset_id: str, relative: str) -> dict:
    """按登记清单读取数据集原始文件并校验 sha256，拒绝越目录或未登记路径。"""
    relative = (relative or "").strip()
    parts = Path(relative).parts
    if not relative or any(part in ("..", "") for part in parts) or Path(relative).is_absolute():
        raise Denied("数据集文件路径非法", "INVALID_PATH", 400)
    with store.connection() as conn:
        row = store.evaluation_repo.dataset_row(conn, dataset_id)
    if row is None:
        raise Denied("评测数据集不存在", "NOT_FOUND", 404)
    files = (row.get("metadata") or {}).get("files") or {}
    expected = files.get(relative)
    if not expected:
        raise Denied("文件不在数据集登记清单内", "NOT_FOUND", 404)
    base = (ROOT / "evals/datasets" / row["version"]).resolve()
    path = (base / relative).resolve()
    if base not in path.parents or not path.is_file():
        raise Denied("数据集文件不存在", "NOT_FOUND", 404)
    payload = path.read_bytes()
    digest = sha256(payload).hexdigest()
    if digest != expected:
        raise Denied("数据集文件摘要不一致，文件可能已被改动", "CORRUPT_DATASET", 409)
    return {"filename": path.name, "payload": payload, "sha256": digest}


def get_run_snapshot(store: Any, p: Principal, run_id: str, *, cursor: str | None, limit: int) -> dict:
    """读取批次对应的数据集内容快照（元信息与原始用例分页）。"""
    with store.connection() as conn:
        current = _require_run(store, conn, p, run_id)
        snapshot_id = current.get("dataset_snapshot_id")
        if not snapshot_id:
            raise Denied("该批次没有数据集内容快照", "NOT_FOUND", 404)
        snapshot = snapshots.snapshot_row(store.evaluation_repo, conn, p.tenant_id, snapshot_id)
        cases = snapshots.snapshot_cases(store.evaluation_repo, conn, p.tenant_id, snapshot_id)
    offset = int(cursor) if cursor else 0
    page = cases[offset:offset + limit]
    following = str(offset + limit) if offset + limit < len(cases) else None
    return {"snapshot": snapshot, "items": page, "next_cursor": following, "total": len(cases)}


def run_matrix(store: Any, p: Principal, *, dataset_id: str | None = None,
               eval_kind: str | None = None, scope: str | None = None, limit: int = 10) -> dict:
    """汇总近期多个评测批次的逐例矩阵视图，含跨批次通过率与抖动标记。"""
    with store.connection() as conn:
        run_rows = store.evaluation_repo.matrix_runs(
            conn, p.tenant_id, visible_owner_id(p),
            dataset_id=dataset_id, eval_kind=eval_kind, scope=scope, limit=limit,
        )
        run_ids = [row["run_id"] for row in run_rows]
        case_rows = store.evaluation_repo.matrix_case_results(conn, p.tenant_id, run_ids)
    grouped: dict[str, dict] = {}
    for row in case_rows:
        suite = row.get("suite") or ""
        canonical = row.get("canonical_case_id") or row["case_id"]
        key = f"{suite}:{canonical}" if suite in ("retrieval", "behavior", "adversarial") else canonical
        entry = grouped.get(key)
        if entry is not None and row["run_id"] in entry["cells"]:
            key = f"{suite}:{row['case_id']}"
            entry = grouped.get(key)
        if entry is None:
            entry = {
                "case_id": row["case_id"],
                "canonical_case_id": row.get("canonical_case_id") or row["case_id"],
                "name": row.get("name") or "",
                "suite": row.get("suite") or "",
                "capability": row.get("capability") or "",
                "difficulty": row.get("difficulty") or "",
                "track": row.get("track") or "",
                "cells": {},
            }
            grouped[key] = entry
        else:
            for field in ("name", "capability", "difficulty", "track"):
                if not entry[field] and row.get(field):
                    entry[field] = row[field]
        entry["cells"][row["run_id"]] = {
            "status": row["status"],
            "score": row["score"],
            "error_kind": row.get("error_kind") or "",
            "metric_scores": row.get("metric_scores") or {},
        }
    cases: list[dict] = []
    for key in sorted(grouped):
        entry = grouped[key]
        statuses = [cell["status"] for cell in entry["cells"].values()]
        assessed = [s for s in statuses if s in ("passed", "failed")]
        passed_cnt = sum(1 for s in assessed if s == "passed")
        entry["pass_rate"] = round(passed_cnt / len(assessed), 4) if assessed else None
        entry["flaky"] = ("passed" in statuses) and ("failed" in statuses)
        cases.append(entry)
    return {"runs": run_rows, "cases": cases}


_INFRA_ERROR_KINDS = frozenset({
    "infra", "infra_error", "timeout", "network", "rate_limit",
    "service_unavailable", "env_error", "environment", "runner_error",
})


def _is_infra_error(error_kind: str) -> bool:
    """判断错误类型是否属于基础设施或环境异常。"""
    normalized = error_kind.strip().lower()
    return bool(normalized) and (normalized in _INFRA_ERROR_KINDS or normalized.startswith("infra"))


def _aggregate_facet_dimension(rows: list[dict], dimension: str) -> list[dict]:
    """按指定分面维度聚合逐例结果计数、通过率与指标均值。"""
    buckets: dict[str, dict] = {}
    metric_accum: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        key = str(row.get(dimension) or "")
        bucket = buckets.setdefault(key, {
            "key": key,
            "total": 0,
            "passed": 0,
            "failed": 0,
            "unassessable": 0,
            "infra_errors": 0,
            "business_failures": 0,
            "pass_rate": None,
            "avg_metric_scores": {},
        })
        bucket["total"] += 1
        status = row["status"]
        if status == "passed":
            bucket["passed"] += 1
        elif status == "failed":
            bucket["failed"] += 1
        elif status == "unassessable":
            bucket["unassessable"] += 1
        error_kind = str(row.get("error_kind") or "")
        if _is_infra_error(error_kind):
            bucket["infra_errors"] += 1
        elif status == "failed" or (error_kind.strip() and status != "passed"):
            bucket["business_failures"] += 1
        scores = row.get("metric_scores") or {}
        if isinstance(scores, dict):
            key_scores = metric_accum.setdefault(key, {})
            for metric_name, metric_val in scores.items():
                if not isinstance(metric_val, bool) and isinstance(metric_val, (int, float)):
                    key_scores.setdefault(metric_name, []).append(float(metric_val))
    result: list[dict] = []
    for key in sorted(buckets):
        bucket = buckets[key]
        assessed = bucket["passed"] + bucket["failed"]
        bucket["pass_rate"] = round(bucket["passed"] / assessed, 4) if assessed > 0 else None
        bucket["avg_metric_scores"] = {
            m: round(sum(vals) / len(vals), 4)
            for m, vals in sorted(metric_accum.get(key, {}).items())
            if vals
        }
        result.append(bucket)
    return result


def run_facets(store: Any, p: Principal, run_id: str) -> dict:
    """按 capability、difficulty、track 与 error_kind 四个维度聚合批次逐例表现。"""
    with store.connection() as conn:
        _require_run(store, conn, p, run_id)
        rows = store.evaluation_repo.run_case_facets_rows(conn, p.tenant_id, run_id)
    return {
        "run_id": run_id,
        "total_cases": len(rows),
        "capability": _aggregate_facet_dimension(rows, "capability"),
        "difficulty": _aggregate_facet_dimension(rows, "difficulty"),
        "track": _aggregate_facet_dimension(rows, "track"),
        "error_kind": _aggregate_facet_dimension(rows, "error_kind"),
    }
