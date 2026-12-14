"""评测中心基线：把指定批次锁定为某数据集版本 + 口径 + 方式的 active 基线。"""

from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.ports import get_evaluation_store


def set_baseline(tx: Any, tenant_id: str, actor_id: str, run_id: str, note: str) -> dict:
    """把指定批次设为基线，旧基线保留历史。

    Args:
        tx: 评测中心事务句柄。
        tenant_id: 租户编号。
        actor_id: 操作账号编号。
        run_id: 批次编号。
        note: 基线备注。

    Returns:
        新建的基线行。

    Raises:
        ValueError: 批次不存在或未关联数据集时抛出。
    """
    store = get_evaluation_store().evaluation_center
    run = store.run_by_id(tx, tenant_id, run_id)
    if run is None:
        raise ValueError(f"评测批次不存在：{run_id}")
    if not run["dataset_id"]:
        raise ValueError(f"评测批次未关联数据集，无法设为基线：{run_id}")
    return store.set_baseline(tx, tenant_id, actor_id, run=run, note=note)


def baseline_for_run(tx: Any, tenant_id: str, run_id: str) -> dict | None:
    """查询某批次已登记的基线行（active 或历史），供幂等回填判断。"""
    return get_evaluation_store().evaluation_center.baseline_for_run(tx, tenant_id, run_id)
