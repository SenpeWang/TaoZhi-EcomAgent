"""任务守卫数据端口适配器。"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.guard import GuardStore, configure_guard_store
from taozhi.infrastructure.persistence.access_repo import load_principal, sources_valid
from taozhi.infrastructure.persistence.database import database_connection
from taozhi.infrastructure.persistence.job_repo import get_job_by_id, update_job_stage


class GuardStoreAdapter(GuardStore):
    """GuardStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def get_job_by_id(self, conn: Any, job_id: str) -> Any:
        """读取任务。"""
        return get_job_by_id(conn, job_id)

    def load_principal(self, conn: Any, user_id: str) -> Any:
        """加载主体权限。"""
        return load_principal(conn, user_id)

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """推进任务阶段。"""
        update_job_stage(conn, *args, **kwargs)

    def sources_valid(self, conn: Any, principal: Any, sources: Any, external: bool = False) -> bool:
        """校验来源可见性。"""
        return bool(sources_valid(conn, principal, sources, external=external))


def configure_default_guard_store() -> None:
    """配置默认任务守卫端口。"""
    configure_guard_store(GuardStoreAdapter())