"""BI 应用端口：指标、维度、任务与权限的数据访问。"""
from __future__ import annotations

from typing import Any


_store: Any | None = None


def configure_bi_store(store: Any) -> None:
    """由组合根注入 BI 数据端口。"""
    global _store
    _store = store


def get_bi_store() -> Any:
    """返回已配置的 BI 数据端口。"""
    if _store is None:
        raise RuntimeError("BI store 未配置；请在组合根调用 configure_bi_store")
    return _store
