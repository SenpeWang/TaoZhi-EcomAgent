"""评测中心完整性自检：校验数据集摘要、快照一致性、基线唯一性与原始报告对象。"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from evals.center import datasets, publish

from taozhi.domain.interfaces.ports import get_evaluation_store


def _check_datasets(failures: list[str]) -> dict:
    """校验最新版本各套件的描述符摘要与用例数。

    Args:
        failures: 失败信息收集列表。

    Returns:
        含版本与通过套件数的统计字典。
    """
    versions = {suite: datasets.current_version(suite) for suite in datasets.SUITES}
    checked = 0
    for suite in datasets.SUITES:
        version = versions[suite]
        try:
            definition = datasets.validate_suite(version, suite)
            cases = datasets.suite_cases(version, suite)
        except ValueError as exc:
            failures.append(f"数据集 {suite}（{version}）内容校验失败：{exc}")
            continue
        expected = int(definition.get("case_count") or 0)
        if expected and len(cases) != expected:
            failures.append(f"数据集 {suite} 用例数 {len(cases)} 与描述符 {expected} 不一致")
        checked += 1
    return {"version": versions["rag_core"], "versions": versions, "checked_suites": checked}


def _check_run_snapshots(tx: Any, tenant_id: str, failures: list[str]) -> dict:
    """校验批次与数据集内容快照的关联、用例数与运行序号。

    Args:
        tx: 评测中心事务句柄。
        tenant_id: 租户编号。
        failures: 失败信息收集列表，原地追加。

    Returns:
        统计字典，含已检批次数、快照数、缺失与重复序号计数。
    """
    rows = get_evaluation_store().evaluation_center.snapshot_integrity_rows(tx, tenant_id)
    stats = {
        "runs_checked": len(rows),
        "runs_with_snapshot": 0,
        "snapshots_checked": 0,
        "snapshot_missing": 0,
        "runs_without_snapshot": 0,
        "run_seq_duplicates": 0,
    }
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        snapshot_id = row.get("dataset_snapshot_id")
        if not snapshot_id:
            stats["runs_without_snapshot"] += 1
            failures.append(f"批次 {row['run_id']} 未关联数据集内容快照")
            continue
        stats["runs_with_snapshot"] += 1
        if row.get("joined_snapshot_id") is None:
            stats["snapshot_missing"] += 1
            failures.append(f"批次 {row['run_id']} 的数据集内容快照不存在：{snapshot_id}")
            continue
        stats["snapshots_checked"] += 1
        if int(row.get("snapshot_case_count") or 0) <= 0:
            failures.append(f"批次 {row['run_id']} 的数据集内容快照 {snapshot_id} 用例数为 0")
        if row.get("run_seq") is None:
            failures.append(f"批次 {row['run_id']} 已绑定快照但缺少运行序号 run_seq")
            continue
        key = (row.get("dataset_id"), row.get("eval_kind"), row.get("scope"), row.get("mode"))
        groups.setdefault(key, []).append(row)
    for key, group in groups.items():
        seqs: dict[int, list[str]] = {}
        for row in group:
            seqs.setdefault(int(row["run_seq"]), []).append(row["run_id"])
        for seq in sorted(seqs):
            if len(seqs[seq]) > 1:
                stats["run_seq_duplicates"] += 1
                failures.append(f"分组 {key} 运行序号 {seq} 重复：{'、'.join(seqs[seq])}")
    return stats


def run_check(tenant_code: str) -> tuple[list[str], dict]:
    """执行入库自检：描述符摘要、快照一致性、基线唯一性、报告对象与用例数一致性。

    Args:
        tenant_code: 租户编码，用于解析租户与账号编号。

    Returns:
        (失败信息列表, 统计字典)；无失败信息表示自检通过。
    """
    failures: list[str] = []
    stats = _check_datasets(failures)
    tenant_id, _actor_id = publish.resolve_owner(tenant_code, "owner")
    store = get_evaluation_store().evaluation_center
    with store.transaction() as tx:
        versions = stats["versions"]
        registered: list[dict] = []
        for suite in datasets.SUITES:
            registered.extend(store.dataset_rows_for_version_suite(tx, versions[suite], suite))
        for row in registered:
            suite = row.get("suite") or ""
            try:
                actual = len(datasets.suite_cases(row["version"], suite))
            except ValueError as exc:
                failures.append(f"数据集 {row['dataset_id']} 用例装载失败：{exc}")
                continue
            if int(row.get("case_count") or 0) != actual:
                failures.append(
                    f"数据集 {row['dataset_id']} 登记用例数 {row.get('case_count')} "
                    f"与用例集 {actual} 不一致"
                )
            stored_cases = store.dataset_cases(tx, row["dataset_id"], suite=suite)
            if stored_cases and len(stored_cases) != actual:
                failures.append(
                    f"数据集 {row['dataset_id']} 入库用例数 {len(stored_cases)} 与用例集 {actual} 不一致"
                )

        duplicate_keys = store.duplicate_active_baselines(tx, tenant_id)
        for row in duplicate_keys:
            failures.append(
                f"基线键存在多条 active：{row['eval_kind']}/{row['dataset_version']}/"
                f"{row['scope']}/{row['mode']}（{row['n']} 条）"
            )

        missing_runs = store.baselines_missing_runs(tx, tenant_id)
        for row in missing_runs:
            failures.append(f"基线批次不存在：{row['baseline_id']}")

        reports = store.report_records(tx)
        for record in reports:
            try:
                payload = store.open_report_object(record["tenant_id"], record["object_key"])
            except Exception as exc:
                failures.append(f"原始报告不可读：{record['run_id']}（{type(exc).__name__}）")
                continue
            if sha256(payload).hexdigest() != record["sha256"]:
                failures.append(f"原始报告摘要不匹配：{record['run_id']}")

        orphan_runs = store.orphan_runs(tx, tenant_id)
        for row in orphan_runs:
            failures.append(f"批次缺少原始报告：{row['run_id']}")

        snapshot_stats = _check_run_snapshots(tx, tenant_id, failures)
        stats.update(
            {
                "datasets": len(registered),
                "runs": store.count_runs(tx, tenant_id),
                "cases": store.count_case_results(tx, tenant_id),
                "baselines_active": store.count_active_baselines(tx, tenant_id),
                "reports_checked": len(reports),
                "orphan_runs": len(orphan_runs),
                **snapshot_stats,
            }
        )
    return failures, stats
