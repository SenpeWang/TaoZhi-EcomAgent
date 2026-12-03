"""BI 应用端口：指标、维度、任务与权限的数据访问。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class BiStore(Protocol):
    """ChatBI 数据访问端口。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        ...

    def get_latest_order_at(self, conn: Any, tenant_id: str) -> Any:
        """返回最新订单时间。"""
        ...

    def get_published_metric_by_key(self, conn: Any, tenant_id: str, key: str) -> Any:
        """按指标键读取已发布指标。"""
        ...

    def get_published_metric_by_id(self, conn: Any, tenant_id: str, metric_id: str) -> Any:
        """按指标编号读取已发布指标。"""
        ...

    def list_published_metrics(self, conn: Any, tenant_id: str) -> Any:
        """列出已发布指标。"""
        ...

    def load_bi_dimensions(self, conn: Any, tenant_id: str) -> Any:
        """加载 BI 维度。"""
        ...

    def can_read_metric(self, conn: Any, principal: Any, metric: Any) -> bool:
        """校验指标读取权限。"""
        ...

    def batch_sources_validity(self, conn: Any, principal: Any, sources: Any) -> Any:
        """批量校验来源可见性。"""
        ...

    def execute_metric(self, conn: Any, principal: Any, metric: Any, intent: Any) -> Any:
        """执行受控指标查询。"""
        ...

    def jsonable_rows(self, rows: Any) -> Any:
        """把查询结果转换为 JSON 可序列化行。"""
        ...

    def list_metrics(self, conn: Any, tenant_id: str) -> Any:
        """列出指标元数据。"""
        ...

    def list_ask_jobs(self, conn: Any, tenant_id: str) -> Any:
        """列出问答任务。"""
        ...


_store: BiStore | None = None


def configure_bi_store(store: BiStore) -> None:
    """由组合根注入 BI 数据端口。"""
    global _store
    _store = store


def get_bi_store() -> BiStore:
    """返回已配置的 BI 数据端口。"""
    if _store is None:
        raise RuntimeError("BI store 未配置；请在组合根调用 configure_bi_store")
    return _store