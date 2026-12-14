"""评测中心分析与对比服务：数据集版本差异、逐例配对比较、指标趋势、回归矩阵与分面聚合。"""

from __future__ import annotations

from typing import Any

from taozhi.application.services.evaluation_queries import compare_pair, decorate_run, require_run
from taozhi.domain import evaluation_metrics
from taozhi.domain.access import visible_owner_id
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied

_INFRA_ERROR_KINDS = frozenset(
    {
        "infra",
        "infra_error",
        "timeout",
        "network",
        "rate_limit",
        "service_unavailable",
        "env_error",
        "environment",
        "runner_error",
    }
)


def _load_cases_for_diff(conn: Any, dataset_repo: Any, dataset_row: dict) -> dict[str, dict]:
    """加载数据集规范化用例并按 canonical_case_id/case_id 建立索引。"""
    dc_rows = dataset_repo.dataset_cases(conn, dataset_row["dataset_id"])
    indexed: dict[str, dict] = {}
    for dc in dc_rows:
        cid = dc["case_id"]
        canonical = dc.get("canonical_case_id") or cid
        suite_name = dc.get("suite") or dataset_row.get("suite") or ""
        item = {
            "case_id": cid,
            "canonical_case_id": canonical,
            "suite": suite_name,
            "capability": dc.get("capability") or "",
            "category": dc.get("category") or "",
            "difficulty": dc.get("difficulty") or "",
            "track": dc.get("track") or "",
            "case_sha256": dc["case_sha256"],
        }
        key = canonical or cid
        if key in indexed:
            key = f"{suite_name}:{cid}"
        indexed[key] = item
    return indexed


def dataset_diff(store: Any, *, base_dataset_id: str, target_dataset_id: str) -> dict:
    """比较两个数据集版本的用例增删改差异，按规范化用例编号配对。"""
    with store.connection() as conn:
        base_row = store.eval_dataset_repo.dataset_row(conn, base_dataset_id)
        target_row = store.eval_dataset_repo.dataset_row(conn, target_dataset_id)
        if base_row is None or target_row is None:
            raise Denied("评测数据集不存在", "NOT_FOUND", 404)
        base_map = _load_cases_for_diff(conn, store.eval_dataset_repo, base_row)
        target_map = _load_cases_for_diff(conn, store.eval_dataset_repo, target_row)
    added: list[dict] = []
    removed: list[dict] = []
    modified: list[dict] = []
    unchanged_count = 0
    for key in sorted(set(base_map) | set(target_map)):
        base_item = base_map.get(key)
        target_item = target_map.get(key)
        if base_item is None and target_item is not None:
            added.append(
                {
                    "case_id": target_item["case_id"],
                    "canonical_case_id": target_item["canonical_case_id"],
                    "suite": target_item["suite"],
                    "capability": target_item["capability"],
                    "category": target_item["category"],
                    "difficulty": target_item["difficulty"],
                    "track": target_item["track"],
                    "base_sha256": None,
                    "target_sha256": target_item["case_sha256"],
                }
            )
        elif target_item is None and base_item is not None:
            removed.append(
                {
                    "case_id": base_item["case_id"],
                    "canonical_case_id": base_item["canonical_case_id"],
                    "suite": base_item["suite"],
                    "capability": base_item["capability"],
                    "category": base_item["category"],
                    "difficulty": base_item["difficulty"],
                    "track": base_item["track"],
                    "base_sha256": base_item["case_sha256"],
                    "target_sha256": None,
                }
            )
        elif base_item is not None and target_item is not None:
            if base_item["case_sha256"] != target_item["case_sha256"]:
                modified.append(
                    {
                        "case_id": target_item["case_id"],
                        "canonical_case_id": target_item["canonical_case_id"],
                        "suite": target_item["suite"],
                        "capability": target_item["capability"],
                        "category": target_item["category"],
                        "difficulty": target_item["difficulty"],
                        "track": target_item["track"],
                        "base_sha256": base_item["case_sha256"],
                        "target_sha256": target_item["case_sha256"],
                    }
                )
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


def compare(store: Any, p: Principal, run_id: str, baseline_id: str) -> dict:
    """按逐例配对比较两个批次，口径或判定器不一致时明确拒绝。"""
    with store.connection() as conn:
        current = require_run(store, conn, p, run_id)
        baseline = require_run(store, conn, p, baseline_id)
        if run_id == baseline_id:
            raise Denied("请选择另一个评测批次作为基线", "INVALID_BASELINE", 422)
        comparison = compare_pair(store, conn, p.tenant_id, current, baseline)
        if comparison is None:
            raise Denied(
                "数据集版本、口径、执行方式和判定器版本必须一致", "INCOMPATIBLE_BASELINE", 422
            )
        return comparison


def trends(
    store: Any,
    p: Principal,
    *,
    eval_kind: str | None,
    dataset_version: str | None,
    scope: str | None,
    mode: str | None,
    limit: int,
) -> dict:
    """返回批次主指标时间序列、active 基线摘要与相对基线的差值。"""
    with store.connection() as conn:
        rows = [
            decorate_run(row)
            for row in store.eval_run_repo.trend_runs(
                conn,
                p.tenant_id,
                visible_owner_id(p),
                eval_kind=eval_kind,
                dataset_version=dataset_version,
                scope=scope,
                mode=mode,
                limit=limit,
            )
        ]
        latest = rows[-1] if rows else None
        resolved_version = dataset_version or (latest or {}).get("dataset_version")
        resolved_scope = scope or (latest or {}).get("scope")
        resolved_mode = mode or (latest or {}).get("mode")
        baseline = None
        if eval_kind and resolved_version and resolved_scope and resolved_mode:
            baseline = store.eval_profile_repo.active_baseline(
                conn,
                p.tenant_id,
                eval_kind=eval_kind,
                dataset_version=resolved_version,
                scope=resolved_scope,
                mode=resolved_mode,
            )
    baseline_rate = baseline["pass_rate"] if baseline else None
    items = []
    for row in rows:
        delta = None
        if baseline_rate is not None and row["pass_rate"] is not None:
            delta = round(row["pass_rate"] - baseline_rate, 4)
        summary = evaluation_metrics.extract(
            eval_kind, row.get("scope") or resolved_scope, row.get("metrics"), row
        )
        run_schema = row.get("metric_schema_version")
        schema_compatible = (
            run_schema == evaluation_metrics.SCHEMA_VERSION if run_schema is not None else False
        )
        items.append(
            {
                "summary": summary,
                "run_id": row["run_id"],
                "created_at": row["created_at"],
                "mode": row["mode"],
                "scope": row["scope"],
                "dataset_version": row["dataset_version"],
                "algorithm_version": row["profile_version_tag"],
                "gate_passed": row["gate_passed"],
                "pass_rate": row["pass_rate"],
                "mean_score": row["mean_score"],
                "latency_p50_ms": row["latency_p50_ms"],
                "latency_p95_ms": row["latency_p95_ms"],
                "total_tokens": row["total_tokens"],
                "is_baseline": row["is_baseline"],
                "comparable": row["comparable"],
                "pass_rate_delta": delta,
                "metric_schema_version": run_schema,
                "schema_compatible": schema_compatible,
            }
        )
    rates = [row["pass_rate"] for row in rows if row["pass_rate"] is not None]
    return {
        "metric_schema": evaluation_metrics.schema(eval_kind, resolved_scope)
        if eval_kind
        else None,
        "dataset_version": resolved_version,
        "scope": resolved_scope,
        "mode": resolved_mode,
        "items": items,
        "aggregate": {
            "batches": len(items),
            "avg_pass_rate": round(sum(rates) / len(rates), 4) if rates else None,
            "best_pass_rate": max(rates) if rates else None,
            "latest_pass_rate": rates[-1] if rates else None,
        },
        "baseline": None
        if baseline is None
        else {
            "baseline_id": baseline["baseline_id"],
            "run_id": baseline["run_id"],
            "note": baseline["note"],
            "created_at": baseline["baseline_created_at"],
            "pass_rate": baseline["pass_rate"],
            "gate_passed": baseline["gate_passed"],
            "report_sha256": baseline["report_sha256"],
        },
    }


def run_matrix(
    store: Any,
    p: Principal,
    *,
    dataset_id: str | None = None,
    eval_kind: str | None = None,
    scope: str | None = None,
    limit: int = 10,
) -> dict:
    """汇总近期多个评测批次的逐例矩阵视图，含跨批次通过率与抖动标记。"""
    with store.connection() as conn:
        run_rows = store.eval_run_repo.matrix_runs(
            conn,
            p.tenant_id,
            visible_owner_id(p),
            dataset_id=dataset_id,
            eval_kind=eval_kind,
            scope=scope,
            limit=limit,
        )
        run_ids = [row["run_id"] for row in run_rows]
        case_rows = store.eval_run_repo.matrix_case_results(conn, p.tenant_id, run_ids)
    grouped: dict[str, dict] = {}
    for row in case_rows:
        suite = row.get("suite") or ""
        canonical = row.get("canonical_case_id") or row["case_id"]
        key = (
            f"{suite}:{canonical}"
            if suite in ("retrieval", "behavior", "adversarial")
            else canonical
        )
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
        bucket = buckets.setdefault(
            key,
            {
                "key": key,
                "total": 0,
                "passed": 0,
                "failed": 0,
                "unassessable": 0,
                "infra_errors": 0,
                "business_failures": 0,
                "pass_rate": None,
                "avg_metric_scores": {},
            },
        )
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
        require_run(store, conn, p, run_id)
        rows = store.eval_run_repo.run_case_facets_rows(conn, p.tenant_id, run_id)
    return {
        "run_id": run_id,
        "total_cases": len(rows),
        "capability": _aggregate_facet_dimension(rows, "capability"),
        "difficulty": _aggregate_facet_dimension(rows, "difficulty"),
        "track": _aggregate_facet_dimension(rows, "track"),
        "error_kind": _aggregate_facet_dimension(rows, "error_kind"),
    }
