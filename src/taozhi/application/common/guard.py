"""任务守卫端口：当前任务、主体与来源权限的数据访问。"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Protocol, runtime_checkable

from taozhi.domain.entities import Principal


@runtime_checkable
class GuardStore(Protocol):
    """工作流任务守卫数据端口；方法签名与仓储函数保持一致。"""

    def connection(self) -> AbstractContextManager[Any]:
        """返回事务上下文。"""
        ...

    def get_job_by_id(self, conn: Any, job_id: str, *, for_update: bool = False) -> dict | None:
        """按任务编号读取任务。"""
        ...

    def update_job_stage(
        self,
        conn: Any,
        tenant_id: str,
        job_id: str,
        run_version: int,
        stage: str,
        progress: int,
        status: str = "running",
    ) -> None:
        """推进任务阶段。"""
        ...

    def load_principal(self, conn: Any, user_id: str) -> Principal:
        """加载主体。"""
        ...

    def sources_valid(
        self, conn: Any, p: Principal, sources: list[dict[str, Any]], external: bool = False
    ) -> bool:
        """校验来源访问权限。"""
        ...


_store: GuardStore | None = None


def configure_guard_store(store: GuardStore) -> None:
    """由组合根注入任务守卫端口。"""
    global _store
    _store = store


def guard_store() -> GuardStore:
    """返回已配置的任务守卫端口。"""
    if _store is None:
        raise RuntimeError("Guard store 未配置；请在组合根调用 configure_guard_store")
    return _store
