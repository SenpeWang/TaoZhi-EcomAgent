"""评测数据端口适配器：复用现有评测与任务仓储。"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.evaluation_store import EvaluationStore, configure_evaluation_store
from taozhi.infrastructure.persistence import evaluation_repo, job_repo
from taozhi.infrastructure.persistence.database import database_connection


class EvaluationStoreAdapter(EvaluationStore):
    """EvaluationStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def dataset_snapshot_row(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取快照元信息。"""
        return evaluation_repo.dataset_snapshot_row(conn, *args, **kwargs)

    def dataset_snapshot_cases(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取快照用例。"""
        return evaluation_repo.dataset_snapshot_cases(conn, *args, **kwargs)

    def dataset_version_rows(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取版本下数据集。"""
        return evaluation_repo.dataset_version_rows(conn, *args, **kwargs)

    def dataset_snapshot_by_bundle(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """按摘要查快照。"""
        return evaluation_repo.dataset_snapshot_by_bundle(conn, *args, **kwargs)

    def insert_dataset_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写入快照。"""
        return evaluation_repo.insert_dataset_snapshot(conn, *args, **kwargs)

    def insert_dataset_snapshot_cases(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写入快照用例。"""
        return evaluation_repo.insert_dataset_snapshot_cases(conn, *args, **kwargs)

    def next_run_seq(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """分配批次序号。"""
        return evaluation_repo.next_run_seq(conn, *args, **kwargs)

    def runs_missing_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """查询缺少快照的批次。"""
        return evaluation_repo.runs_missing_snapshot(conn, *args, **kwargs)

    def dataset_row(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取数据集。"""
        return evaluation_repo.dataset_row(conn, *args, **kwargs)

    def set_run_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """绑定批次快照。"""
        return evaluation_repo.set_run_snapshot(conn, *args, **kwargs)

    def insert_audit_log(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写审计日志。"""
        return evaluation_repo.insert_audit_log(conn, *args, **kwargs)

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """更新任务阶段。"""
        job_repo.update_job_stage(conn, *args, **kwargs)

    def get_job_by_id(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取任务。"""
        return job_repo.get_job_by_id(conn, *args, **kwargs)

    def complete_job(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """写入任务终态。"""
        job_repo.complete_job(conn, *args, **kwargs)


def configure_default_evaluation_store() -> None:
    """配置默认评测数据端口。"""
    configure_evaluation_store(EvaluationStoreAdapter())