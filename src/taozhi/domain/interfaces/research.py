"""Research 任务持久化端口：任务、会话、权限、检查点与任务板。"""
from __future__ import annotations

from typing import Any


_store: Any | None = None


def configure_research_store(store: Any) -> None:
    """由组合根注入 Research 数据端口。"""
    global _store
    _store = store


def get_research_store() -> Any:
    """返回已配置的 Research 数据端口。"""
    if _store is None:
        raise RuntimeError("Research store 未配置；请在组合根调用 configure_research_store")
    return _store
