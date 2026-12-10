"""评测中心历史数据集版本前缀迁移：v1…/v2…/v3… → rag_v…/agent_v…。

只处理版本号缺少体系前缀的存量行；已是 `rag_`/`agent_` 前缀的行保持不动。
默认 dry-run 只返回计划；`apply` 在调用方事务内完成迁移并写审计。
"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.ports import get_evaluation_store

PREFIX_BY_KIND = {"rag": "rag_", "agent": "agent_"}


def target_version(eval_kind: str, version: str) -> str:
    """返回带体系前缀的版本号；已带前缀时原样返回。"""
    prefix = PREFIX_BY_KIND.get(eval_kind)
    if prefix is None:
        raise ValueError(f"未知评测类型：{eval_kind}")
    if version.startswith(("rag_", "agent_")):
        return version
    return f"{prefix}{version}"


def target_dataset_id(suite: str, version: str) -> str:
    """由套件与带前缀版本生成数据集编号。"""
    return f"{suite}-{version}"


def rewrite_files(eval_kind: str, files: dict[str, Any]) -> dict[str, Any]:
    """把旧 metadata.files 的 `rag/`、`agent/` 前缀去掉，匹配新版本目录。"""
    prefix = f"{eval_kind}/"
    return {key[len(prefix):] if key.startswith(prefix) else key: value
            for key, value in files.items()}


def _old_datasets(tx: Any) -> list[dict]:
    """列出尚未带 rag_/agent_ 前缀的历史数据集。

    Args:
        tx: 评测中心事务句柄。

    Returns:
        待迁移的数据集行列表。
    """
    return get_evaluation_store().evaluation_center.migration_old_datasets(tx)


def _children(tx: Any, dataset_id: str) -> dict[str, int]:
    """统计数据集下的批次与基线引用数。

    Args:
        tx: 评测中心事务句柄。
        dataset_id: 数据集编号。

    Returns:
        含 runs 与 baselines 计数的字典。
    """
    return get_evaluation_store().evaluation_center.dataset_reference_counts(tx, dataset_id)


def plan(tx: Any) -> dict:
    """只读生成迁移计划：新建/合并的数据集、需更新的子表与旧行。"""
    store = get_evaluation_store().evaluation_center
    operations = []
    for row in _old_datasets(tx):
        version = target_version(row["eval_kind"], row["version"])
        dataset_id = target_dataset_id(row["suite"], version)
        existing = store.dataset_row(tx, dataset_id)
        children = _children(tx, row["dataset_id"])
        operations.append({
            "from_dataset_id": row["dataset_id"],
            "from_version": row["version"],
            "to_dataset_id": dataset_id,
            "to_version": version,
            "action": "merge" if existing is not None else "create",
            "runs": children["runs"],
            "baselines": children["baselines"],
        })
    profiles = store.migration_old_profiles(tx)
    return {
        "apply": False,
        "datasets": operations,
        "profiles": [{
            "eval_kind": item["eval_kind"],
            "from_version": item["dataset_version"],
            "to_version": target_version(item["eval_kind"], item["dataset_version"]),
            "count": int(item["n"]),
        } for item in profiles],
    }


def apply(tx: Any) -> dict:
    """执行迁移：创建/合并数据集、重挂批次/基线/算法版本，删旧行并写审计。"""
    store = get_evaluation_store().evaluation_center
    operations = []
    affected: dict[str, dict] = {}
    for row in _old_datasets(tx):
        eval_kind = row["eval_kind"]
        version = target_version(eval_kind, row["version"])
        dataset_id = target_dataset_id(row["suite"], version)
        existing = store.dataset_row(tx, dataset_id)
        if existing is None:
            metadata = dict(row.get("metadata") or {})
            metadata["files"] = rewrite_files(eval_kind, dict(metadata.get("files") or {}))
            migrated_cases = [
                item["case_payload"]
                for item in store.dataset_cases(tx, row["dataset_id"], suite=row["suite"])
                if isinstance(item.get("case_payload"), dict)
            ]
            store.upsert_dataset(tx, {
                "dataset_id": dataset_id,
                "name": row["name"],
                "eval_kind": eval_kind,
                "version": version,
                "description": row.get("description") or "",
                "source": row.get("source") or "live",
                "suite": row["suite"],
                "status": row.get("status") or "frozen",
                "source_corpus_sha256": row.get("source_corpus_sha256") or "",
                "content_sha256": row.get("content_sha256") or "",
                "case_count": int(row.get("case_count") or 0),
                "cases": migrated_cases,
                "metadata": metadata,
                "schema_version": int(row.get("schema_version") or 1),
            })
            action = "create"
        else:
            action = "merge"
        moved = store.move_runs_to_dataset(tx, row["dataset_id"], dataset_id, version)
        baselines = store.update_baseline_dataset(tx, row["dataset_id"], dataset_id, version)
        remaining = _children(tx, row["dataset_id"])
        if remaining["runs"] or remaining["baselines"]:
            raise ValueError(f"{row['dataset_id']} 仍有子引用，迁移中止")
        store.delete_dataset(tx, row["dataset_id"])
        operations.append({
            "from_dataset_id": row["dataset_id"],
            "to_dataset_id": dataset_id,
            "to_version": version,
            "action": action,
            "runs": moved,
            "baselines": baselines,
        })
        for item in store.dataset_run_owners(tx, dataset_id):
            affected.setdefault(item["tenant_id"], item["owner_id"])

    profiles = store.prefix_profile_dataset_versions(tx)

    for tenant_id, owner_id in affected.items():
        store.insert_audit_log(
            tx, tenant_id, owner_id, "migrate_dataset_versions", tenant_id,
            {"datasets": operations, "profiles_updated": profiles},
        )
    return {"apply": True, "datasets": operations, "profiles_updated": profiles}