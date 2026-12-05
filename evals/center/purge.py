"""评测中心数据清理：清理历史版本与旧批次，默认仅预演，执行时留审计。

清理口径：
- legacy：删除已归档数据集及其全部批次、基线、原始报告对象（保留 V1 数据集与算法版本）；
- runs：删除全部批次、基线、算法版本与原始报告对象（保留数据集登记，便于重新跑基线）；
- all：在 runs 基础上删除数据集登记（跨租户资产，破坏性最强）。
"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.ports import get_evaluation_store

MODES = ("legacy", "runs", "all")


def _target_scope(tx: Any, tenant_id: str, mode: str) -> tuple[list[str], list[str]]:
    """返回待清理的批次编号与数据集编号。"""
    store = get_evaluation_store().evaluation_center
    if mode == "legacy":
        datasets = store.archived_dataset_ids(tx)
        runs = store.archived_run_ids(tx, tenant_id)
        return runs, datasets
    runs = store.tenant_run_ids(tx, tenant_id)
    datasets = [] if mode == "runs" else store.dataset_ids(tx)
    return runs, datasets


def purge(*, tenant_id: str, actor_id: str, mode: str, include_audit: bool = False,
          dry_run: bool = True) -> dict:
    """按口径清理评测中心数据；dry_run=True 时只统计不写入。"""
    if mode not in MODES:
        raise ValueError(f"清理口径仅支持 {'、'.join(MODES)}")
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        runs, datasets = _target_scope(tx, tenant_id, mode)
        stats: dict[str, Any] = {
            "mode": mode, "dry_run": dry_run, "runs": len(runs), "datasets": len(datasets),
            "cases": 0, "reports": 0, "baselines": 0, "profiles": 0, "audits": 0, "objects_removed": 0,
        }
        if runs:
            stats["cases"] = store.case_result_count(tx, tenant_id, runs)
            report_rows = store.report_objects(tx, tenant_id, runs)
        else:
            report_rows = []
        stats["reports"] = len(report_rows)
        scoped = mode == "legacy" and bool(runs)
        stats["baselines"] = store.baseline_count(
            tx, tenant_id,
            run_ids=runs if scoped else None, dataset_ids=datasets if scoped else None)
        if mode in ("runs", "all"):
            stats["profiles"] = store.profile_count(tx, tenant_id)
        if include_audit:
            stats["audits"] = store.audit_log_count(tx, tenant_id)
        if dry_run:
            return stats

        for row in report_rows:
            try:
                store.remove_report_object(row["tenant_id"], row["object_key"])
                stats["objects_removed"] += 1
            except Exception:
                continue
        if mode == "legacy":
            store.delete_baselines(tx, tenant_id, run_ids=runs, dataset_ids=datasets)
        else:
            store.delete_baselines(tx, tenant_id)
        if runs:
            store.delete_runs(tx, tenant_id, runs)
        if mode in ("runs", "all"):
            store.delete_profiles(tx, tenant_id)
        if datasets:
            store.delete_datasets(tx, datasets)
        if include_audit:
            store.delete_audit_logs(tx, tenant_id)
        store.insert_audit_log(
            tx, tenant_id, actor_id, "purge_data", mode,
            {"mode": mode, "runs": stats["runs"], "datasets": stats["datasets"], "cases": stats["cases"],
             "reports": stats["reports"], "baselines": stats["baselines"], "profiles": stats["profiles"],
             "audits": stats["audits"], "objects_removed": stats["objects_removed"]},
        )
    return stats