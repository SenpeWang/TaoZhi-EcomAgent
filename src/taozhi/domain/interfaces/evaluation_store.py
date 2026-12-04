"""评测数据端口：数据集快照、批次序号、审计与任务终态。"""
from __future__ import annotations

from typing import Any


_store: Any | None = None


def configure_evaluation_store(store: Any) -> None:
    """由组合根注入评测数据端口。"""
    global _store
    _store = store


def get_evaluation_store() -> Any:
    """返回已配置的评测数据端口。"""
    if _store is None:
        raise RuntimeError("Evaluation store 未配置；请在组合根调用 configure_evaluation_store")
    return _store
