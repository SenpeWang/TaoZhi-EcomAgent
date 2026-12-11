"""受控企业知识库检索、目录浏览与章节深读工具（RBAC 权限前置过滤与脱敏）。"""
from __future__ import annotations

from typing import Any, Dict, List

from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.mcp import current_tool_principal
from taozhi.domain.privacy import redact
from taozhi.infrastructure.knowledge.retriever import search_documents as retrieve_authorized_documents
from taozhi.infrastructure.persistence.database import database_connection, fetch_all
from taozhi.infrastructure.persistence.document_repo import readable_published_documents


def _require_principal() -> Any:
    """读取当前执行主体，未绑定时立即拒绝。"""
    principal = current_tool_principal()
    if principal is None:
        raise Denied("未绑定执行主体权限，禁止访问企业知识库", "AUTH_REQUIRED", 403)
    return principal


def search_documents(query: str, limit: int = 5, timeout: float = 10.0) -> list[dict]:
    """在当前主体有权访问的企业文档集内执行混合检索，返回可核对片段。"""
    del timeout
    clean_query = query.strip()
    if not clean_query:
        return []
    principal = _require_principal()
    safe_limit = max(1, min(int(limit), 20))
    with database_connection() as conn:
        rows = retrieve_authorized_documents(conn, principal, clean_query, limit=safe_limit)
    return [
        {
            "doc_id": str(row["document_id"]),
            "code": str(row.get("code") or row["document_id"]),
            "title": str(row["title"]),
            "level": int(row["level"]),
            "snippet": str(row["quote"]),
            "source": "local-document",
        }
        for row in rows[:safe_limit]
    ]


def list_documents(query: str = "", level: int = 0, limit: int = 20) -> List[Dict[str, Any]]:
    """按主体 RBAC 权限浏览已发布企业文档目录，可按标题关键词或密级过滤。"""
    principal = _require_principal()
    safe_limit = max(1, min(int(limit), 50))
    needle = str(query or "").strip().lower()
    filter_level = int(level or 0)
    with database_connection() as conn:
        allowed = readable_published_documents(conn, principal)
    items: List[Dict[str, Any]] = []
    for doc_id, doc in allowed.items():
        title = str(doc.get("title") or "")
        doc_level = int(doc.get("level") or 1)
        if filter_level and doc_level != filter_level:
            continue
        if needle and needle not in title.lower() and needle not in str(doc_id).lower():
            continue
        items.append(
            {
                "doc_id": str(doc_id),
                "title": title if principal.superuser else redact(title),
                "level": doc_level,
                "scope": str(doc.get("scope") or "company"),
                "version": int(doc.get("current_version") or 1),
                "source": "local-document",
            }
        )
    items.sort(key=lambda row: (row["level"], row["doc_id"]))
    return items[:safe_limit]


def read_document_section(
    doc_id: str,
    page_start: int = 0,
    page_end: int = 0,
    ordinal_start: int = 0,
    ordinal_end: int = 5,
    max_chars: int = 4000,
) -> Dict[str, Any]:
    """在权限验证后连续深读指定企业文档的页面区间或切片区间，保留完整表格与条款上下文。"""
    principal = _require_principal()
    clean_id = str(doc_id or "").strip()
    if not clean_id:
        raise ValueError("doc_id 不能为空")
    char_limit = max(200, min(int(max_chars), 16000))
    with database_connection() as conn:
        allowed = readable_published_documents(conn, principal)
        doc = allowed.get(clean_id)
        if doc is None:
            raise Denied(f"文档 {clean_id} 不存在或当前主体无权访问", "DOCUMENT_FORBIDDEN", 403)
        ver = int(doc.get("published_version") or doc.get("current_version") or 1)
        if int(page_start or 0) > 0:
            p_end = max(int(page_start), int(page_end or page_start))
            rows = fetch_all(
                conn,
                "SELECT ordinal, page, text FROM chunks "
                "WHERE tenant_id=%s AND document_id=%s AND version=%s AND page BETWEEN %s AND %s "
                "ORDER BY ordinal",
                (principal.tenant_id, clean_id, ver, int(page_start), p_end),
            )
        else:
            o_start = max(0, int(ordinal_start))
            o_end = max(o_start, min(o_start + 20, int(ordinal_end)))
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
