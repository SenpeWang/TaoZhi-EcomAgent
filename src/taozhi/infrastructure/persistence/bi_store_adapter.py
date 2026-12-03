"""BI 数据端口适配器：复用现有指标仓储、权限与任务仓储。"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.bi import BiStore, configure_bi_store
from taozhi.infrastructure.persistence import bi_repo, job_repo, metric_execution
from taozhi.infrastructure.persistence.access_repo import batch_sources_validity, can_read_metric
from taozhi.infrastructure.persistence.database import database_connection


class BiStoreAdapter(BiStore):
    """BiStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def get_latest_order_at(self, conn: Any, tenant_id: str) -> Any:
        """返回最新订单时间。"""
        return bi_repo.get_latest_order_at(conn, tenant_id)

    def get_published_metric_by_key(self, conn: Any, tenant_id: str, key: str) -> Any:
        """按指标键读取已发布指标。"""
        return bi_repo.get_published_metric_by_key(conn, tenant_id, key)

    def get_published_metric_by_id(self, conn: Any, tenant_id: str, metric_id: str) -> Any:
        """按指标编号读取已发布指标。"""
        return bi_repo.get_published_metric_by_id(conn, tenant_id, metric_id)

    def list_published_metrics(self, conn: Any, tenant_id: str) -> Any:
        """列出已发布指标。"""
        return bi_repo.list_published_metrics(conn, tenant_id)

    def load_bi_dimensions(self, conn: Any, tenant_id: str) -> Any:
        """加载 BI 维度。"""
        return bi_repo.load_bi_dimensions(conn, tenant_id)

    def can_read_metric(self, conn: Any, principal: Any, metric: Any) -> bool:
        """校验指标读取权限。"""
        return bool(can_read_metric(conn, principal, metric))

    def batch_sources_validity(self, conn: Any, principal: Any, sources: Any) -> Any:
        """批量校验来源可见性。"""
        return batch_sources_validity(conn, principal, sources)

    def execute_metric(self, conn: Any, principal: Any, metric: Any, intent: Any) -> Any:
        """执行受控指标查询。"""
        return metric_execution.execute_metric(conn, principal, metric, intent)

    def jsonable_rows(self, rows: Any) -> Any:
        """转换 JSON 可序列化行。"""
        return metric_execution.jsonable_rows(rows)

    def list_metrics(self, conn: Any, tenant_id: str) -> Any:
        """列出指标元数据。"""
        return metric_execution.list_metrics(conn, tenant_id)

    def list_ask_jobs(self, conn: Any, tenant_id: str) -> Any:
        """列出问答任务。"""
        return job_repo.list_ask_jobs(conn, tenant_id)


def configure_default_bi_store() -> None:
    """配置默认 BI 数据端口。"""
    configure_bi_store(BiStoreAdapter())