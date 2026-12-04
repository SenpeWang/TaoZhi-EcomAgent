"""服务层数据端口：任务、文档、评测、追踪与知识服务的统一数据访问。"""
from __future__ import annotations

from typing import Any, Protocol

from .store_capabilities import ConnectionStore


class ServicesStore(ConnectionStore, Protocol):
    """服务层统一数据访问端口。"""



_store: ServicesStore | None = None


def configure_services_store(store: ServicesStore) -> None:
    """由组合根注入服务层数据端口。"""
    global _store
    _store = store


def get_services_store() -> ServicesStore:
    """返回已配置的服务层数据端口。"""
    if _store is None:
        raise RuntimeError("Services store 未配置；请在组合根调用 configure_services_store")
    return _store
