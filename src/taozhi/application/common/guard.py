"""任务守卫端口：当前任务、主体与来源权限的数据访问。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from taozhi.application.common.store_capabilities import ConnectionStore, JobLifecycleStore, AccessStore


@runtime_checkable
class GuardStore(ConnectionStore, JobLifecycleStore, AccessStore, Protocol):
    """工作流任务守卫数据端口。"""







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
