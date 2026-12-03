"""文档应用端口：解析、存储、索引、嵌入与资料仓储。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class DocumentStore(Protocol):
    """文档应用使用的粗粒度数据端口。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        ...


_store: DocumentStore | None = None


def configure_document_store(store: DocumentStore) -> None:
    """由组合根注入文档数据端口。"""
    global _store
    _store = store


def get_document_store() -> DocumentStore:
    """返回已配置的文档数据端口。"""
    if _store is None:
        raise RuntimeError("Document store 未配置；请在组合根调用 configure_document_store")
    return _store