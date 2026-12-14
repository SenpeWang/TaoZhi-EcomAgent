"""受控企业知识库检索、目录浏览与章节深读工具（RBAC 权限前置过滤与脱敏）。"""

from __future__ import annotations

from typing import Any, Literal

from taozhi.domain.errors import Denied
from taozhi.domain.privacy import redact
from taozhi.domain.tool_context import current_tool_principal
from taozhi.infrastructure.knowledge.retriever import (
    search_documents as retrieve_authorized_documents,
)
from taozhi.infrastructure.persistence.database import database_connection, fetch_all
from taozhi.infrastructure.persistence.document_repo import readable_published_documents


def _require_principal() -> Any:
    """读取当前执行主体，未绑定时立即拒绝。"""
    principal = current_tool_principal()
    if principal is None:
        raise Denied("未绑定执行主体权限，禁止访问企业知识库", "AUTH_REQUIRED", 403)
    return principal


def search_documents(
    query: str = "",
    mode: Literal["search", "list"] = "search",
    level: int = 0,
    limit: int = 5,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """在当前主体 RBAC 权限内检索企业文档正文片段或浏览已发布文档目录。"""
    del timeout
    clean_mode = str(mode or "search").strip().lower()
    if clean_mode not in ("search", "list"):
        raise ValueError("mode 仅支持 search 或 list")
    filter_level = int(level or 0)
    if not 0 <= filter_level <= 3:
        raise ValueError("level 必须在 0-3 区间")
    principal = _require_principal()

    if clean_mode == "list":
        safe_limit = max(1, min(int(limit), 50))
        needle = str(query or "").strip().lower()
        with database_connection() as conn:
            allowed = readable_published_documents(conn, principal)
        items: list[dict[str, Any]] = []
        for doc_id, doc in allowed.items():
            title = str(doc.get("title") or "")
            code = str(doc.get("code") or doc_id)
            doc_level = int(doc.get("level") or 1)
            if filter_level and doc_level != filter_level:
                continue
            if (
                needle
                and needle not in title.lower()
                and needle not in str(doc_id).lower()
                and needle not in code.lower()
            ):
                continue
            ver = int(doc.get("published_version") or doc.get("current_version") or 1)
            scope = str(doc.get("scope") or "company")
            items.append(
                {
                    "doc_id": str(doc_id),
                    "code": code,
                    "title": title if principal.superuser else redact(title),
                    "level": doc_level,
                    "snippet": f"scope={scope} | version=v{ver}",
                    "source": "local-document",
                }
            )
        items.sort(key=lambda row: (row["level"], row["doc_id"]))
        return items[:safe_limit]

    clean_query = str(query or "").strip()
    if not clean_query:
        return []
    safe_limit = max(1, min(int(limit), 20))
    with database_connection() as conn:
        rows = retrieve_authorized_documents(
            conn,
            principal,
            clean_query,
            limit=max(safe_limit * 2, safe_limit) if filter_level else safe_limit,
        )
    filtered = [row for row in rows if not filter_level or int(row["level"]) == filter_level]
    return [
        {
            "doc_id": str(row["document_id"]),
            "code": str(row.get("code") or row["document_id"]),
            "title": str(row["title"]),
            "level": int(row["level"]),
            "snippet": str(row["quote"]),
            "source": "local-document",
        }
        for row in filtered[:safe_limit]
    ]


def read_document_section(
    doc_id: str,
    page_start: int = 0,
    page_end: int = 0,
    ordinal_start: int = 0,
    ordinal_end: int = 5,
    max_chars: int = 4000,
) -> dict[str, Any]:
    """在权限验证后连续深读指定企业文档的页面区间或切片区间，保留完整表格与条款上下文。"""
    principal = _require_principal()
    clean_id = str(doc_id or "").strip()
    if not clean_id:
        raise ValueError("doc_id 不能为空")
    p_start = int(page_start or 0)
    p_end_raw = int(page_end or 0)
    o_start = int(ordinal_start or 0)
    o_end_raw = int(ordinal_end or 0)
    if p_start > 0 and p_end_raw > 0 and p_end_raw < p_start:
        raise ValueError("page_end 不能小于 page_start")
    if p_start == 0 and o_end_raw < o_start:
        raise ValueError("ordinal_end 不能小于 ordinal_start")
    char_limit = max(200, min(int(max_chars), 16000))
    with database_connection() as conn:
        allowed = readable_published_documents(conn, principal)
        doc = allowed.get(clean_id)
        if doc is None:
            raise Denied(f"文档 {clean_id} 不存在或当前主体无权访问", "DOCUMENT_FORBIDDEN", 403)
        ver = int(doc.get("published_version") or doc.get("current_version") or 1)
        if p_start > 0:
            p_end = max(p_start, p_end_raw or p_start)
            rows = fetch_all(
                conn,
                "SELECT ordinal, page, text FROM chunks "
                "WHERE tenant_id=%s AND document_id=%s AND version=%s AND page BETWEEN %s AND %s "
                "ORDER BY ordinal",
                (principal.tenant_id, clean_id, ver, p_start, p_end),
            )
        else:
            o_start = max(0, o_start)
            o_end = max(o_start, min(o_start + 20, o_end_raw))
            rows = fetch_all(
                conn,
                "SELECT ordinal, page, text FROM chunks "
                "WHERE tenant_id=%s AND document_id=%s AND version=%s AND ordinal BETWEEN %s AND %s "
                "ORDER BY ordinal",
                (principal.tenant_id, clean_id, ver, o_start, o_end),
            )
    raw_chunks = [str(r["text"]) for r in rows if r.get("text")]
    joined = "\n\n".join(raw_chunks)
    if not principal.superuser:
        joined = redact(joined)
    truncated = len(joined) > char_limit
    title = str(doc.get("title") or "")
    return {
        "doc_id": clean_id,
        "title": title if principal.superuser else redact(title),
        "level": int(doc.get("level") or 1),
        "version": ver,
        "chunk_count": len(rows),
        "content": joined[:char_limit],
        "truncated": truncated,
        "source": "local-document",
    }
