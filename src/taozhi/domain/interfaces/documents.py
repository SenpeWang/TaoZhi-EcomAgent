"""文档应用端口：解析、存储、切片、嵌入与索引。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class DocumentError(Exception):
    """文档端口错误基类。"""


class UnsupportedFormat(DocumentError):
    """原件格式不受支持。"""


class ParseError(DocumentError):
    """原件解析失败。"""


class EmbeddingUnavailable(DocumentError):
    """嵌入服务不可用。"""


@dataclass(frozen=True)
class ParsedDocument:
    """解析结果：合并正文与分页文本。"""

    body: str
    pages: list[tuple[int, str]]


@dataclass(frozen=True)
class ChunkSpec:
    """待写入索引的切片。"""

    chunk_id: str
    ordinal: int
    page: int
    text: str


@dataclass(frozen=True)
class DocumentSpec:
    """导入清单中的一份文档。"""

    doc_id: str
    code: str
    title: str
    category: str
    level: int
    scope: str
    ai_allowed: bool
    mime_type: str
    file: str


@runtime_checkable
class DocumentChunker(Protocol):
    """按结构边界与 Token 预算切分分页文档正文。"""

    def split(
        self,
        pages: list[tuple[int, str]],
        doc_id: str,
        version: int,
        *,
        max_tokens: int,
        overlap_tokens: int,
        context_header: str = "",
    ) -> list[ChunkSpec]:
        """将分页文档正文切分为带稳定编号与页码的切片列表。"""
        ...


@runtime_checkable
class DocumentParser(Protocol):
    """把原件字节解析为分页文本。"""

    def parse(self, data: bytes, mime_type: str) -> ParsedDocument:
        """解析原件；格式不支持或失败时抛 DocumentError 子类。"""


@runtime_checkable
class BlobStore(Protocol):
    """归档原件；租户隔离由调用参数显式传入。"""

    def put(self, tenant_id: str, blob_name: str, data: bytes) -> None:
        """写入原件。"""

    def open(self, tenant_id: str, blob_name: str) -> bytes:
        """读取原件。"""

    def remove(self, tenant_id: str, blob_name: str) -> None:
        """删除原件（失败回滚补偿）。"""


@runtime_checkable
class EmbeddingEncoder(Protocol):
    """文本嵌入与可用性契约。"""

    def encode(self, texts: list[str]) -> list[list[float]]:
        """返回与输入等长的向量列表。"""

    def available(self) -> bool:
        """返回嵌入服务是否可用。"""

    def encode_passages(self, texts: list[str]) -> list[list[float]]:
        """把段落文本编码为向量。"""

    def encode_query(self, text: str) -> list[float]:
        """把查询文本编码为向量。"""


@runtime_checkable
class LexicalIndex(Protocol):
    """BM25/ES 文本索引适配器。"""

    def replace(self, tenant_id: str, doc_id: str, version: int, chunks: list[ChunkSpec]) -> None:
        """替换一份文档的索引。"""

    def delete(self, tenant_id: str, doc_id: str, version: int) -> None:
        """删除一份文档的索引。"""


@runtime_checkable
class DocumentRepository(Protocol):
    """文档与版本持久化。"""

    def purge_business_documents(self, tenant_id: str) -> int:
        """清理旧业务文档并返回数量。"""

    def save(
        self,
        tenant_id: str,
        creator_id: str,
        spec: DocumentSpec,
        body: str,
        content_hash: str,
        blob_name: str,
        chunks: list[ChunkSpec],
        vectors: list[list[float]],
    ) -> None:
        """保存文档、版本、切片与向量。"""
        ...

    def resolve_tenant(self, tenant_code: str) -> str:
        """解析租户编号。"""

    def admin_creator(self, tenant_id: str) -> str:
        """返回管理员账号编号。"""
