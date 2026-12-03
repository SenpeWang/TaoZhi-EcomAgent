"""任务守卫端口：当前任务、主体与来源权限的数据访问。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class GuardStore(Protocol):
    """工作流任务守卫所需的数据访问端口。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        ...

    def get_job_by_id(self, conn: Any, job_id: str) -> Any:
        """按编号读取任务。"""
        ...

    def load_principal(self, conn: Any, user_id: str) -> Any:
        """加载主体权限。"""
        ...

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """推进任务阶段。"""
        ...

    def sources_valid(self, conn: Any, principal: Any, sources: Any, external: bool = False) -> bool:
        """校验来源可见性。"""
        ...


_store: GuardStore | None = None


def configure_guard_store(store: GuardStore) -> None:
    """由组合根注入任务守卫端口。"""
    global _store
    _store = store


def get_guard_store() -> GuardStore:
    """返回已配置的任务守卫端口。"""
    if _store is None:
        raise RuntimeError("Guard store 未配置；请在组合根调用 configure_guard_store")
    return _store