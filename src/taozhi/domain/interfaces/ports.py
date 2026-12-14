"""数据端口注册表：组合根注入，接口与后台任务读取。"""

from __future__ import annotations

from typing import Any

_stores: dict[str, Any] = {}


def _configure(name: str, store: Any) -> None:
    """登记数据端口。"""
    _stores[name] = store


def _get(name: str, label: str) -> Any:
    """读取数据端口。"""
    store = _stores.get(name)
    if store is None:
        raise RuntimeError(f"{label} store 未配置；请在组合根注入")
    return store


def configure_services_store(store: Any) -> None:
    """注入 services 数据端口。"""
    _configure("services", store)


def get_services_store() -> Any:
    """返回 services 数据端口。"""
    return _get("services", "services")


def configure_document_store(store: Any) -> None:
    """注入 document 数据端口。"""
    _configure("document", store)


def get_document_store() -> Any:
    """返回 document 数据端口。"""
    return _get("document", "document")


def configure_bi_store(store: Any) -> None:
    """注入 bi 数据端口。"""
    _configure("bi", store)


def get_bi_store() -> Any:
    """返回 bi 数据端口。"""
    return _get("bi", "bi")


def configure_evaluation_store(store: Any) -> None:
    """注入 evaluation 数据端口。"""
    _configure("evaluation", store)


def get_evaluation_store() -> Any:
    """返回 evaluation 数据端口。"""
    return _get("evaluation", "evaluation")


def configure_research_store(store: Any) -> None:
    """注入 research 数据端口。"""
    _configure("research", store)


def get_research_store() -> Any:
    """返回 research 数据端口。"""
    return _get("research", "research")
