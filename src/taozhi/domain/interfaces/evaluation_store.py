"""评测数据端口：数据集快照、批次序号、审计与任务终态。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .store_capabilities import JobCompleteStore, ConnectionStore, JobLifecycleStore


@runtime_checkable
class EvaluationStore(ConnectionStore, JobLifecycleStore, JobCompleteStore, Protocol):
    """评测批次、数据集与报告数据端口。"""


    def dataset_snapshot_row(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取快照元信息。"""
        ...

    def dataset_snapshot_cases(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取快照用例。"""
        ...

    def dataset_version_rows(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取版本下已登记数据集。"""
        ...

    def dataset_snapshot_by_bundle(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """按内容摘要查快照。"""
        ...

    def insert_dataset_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写入快照。"""
        ...

    def insert_dataset_snapshot_cases(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写入快照用例。"""
        ...

    def next_run_seq(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """分配批次序号。"""
        ...

    def runs_missing_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """查询缺少快照的历史批次。"""
        ...

    def dataset_row(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取数据集记录。"""
        ...

    def set_run_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """绑定批次快照。"""
        ...

    def insert_audit_log(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写审计日志。"""
        ...




_store: EvaluationStore | None = None


def configure_evaluation_store(store: EvaluationStore) -> None:
    """由组合根注入评测数据端口。"""
    global _store
    _store = store


def get_evaluation_store() -> EvaluationStore:
    """返回已配置的评测数据端口。"""
    if _store is None:
        raise RuntimeError("Evaluation store 未配置；请在组合根调用 configure_evaluation_store")
    return _store
