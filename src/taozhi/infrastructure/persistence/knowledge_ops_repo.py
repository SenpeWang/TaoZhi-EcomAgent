"""企业知识问答反馈（knowledge_feedback）与知识缺口处理态（knowledge_gap_resolutions）仓储。"""

from __future__ import annotations

import secrets
from typing import Any

from taozhi.infrastructure.persistence.database import fetch_all, fetch_one


def _present_feedback_row(row: dict[str, Any]) -> dict[str, Any]:
    """标准化单条问答反馈返回字典。"""
    updated_at = row.get("updated_at")
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "user_id": row["user_id"],
        "rating": row["rating"],
        "reason": row.get("reason") or "",
        "comment": row.get("comment") or "",
        "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
    }


def upsert_feedback(
    conn: Any,
    *,
    tenant_id: str,
    job_id: str,
    user_id: str,
    rating: str,
    reason: str = "",
    comment: str = "",
) -> dict[str, Any]:
    """幂等写入或更新用户对某条问答任务的满意度反馈。"""
    fid = "fb_" + secrets.token_hex(12)
    row = fetch_one(
        conn,
        "INSERT INTO knowledge_feedback(id,tenant_id,job_id,user_id,rating,reason,comment) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (job_id, user_id) DO UPDATE SET "
        "rating=EXCLUDED.rating, reason=EXCLUDED.reason, comment=EXCLUDED.comment, updated_at=now() "
        "RETURNING id,job_id,user_id,rating,reason,comment,updated_at",
        (fid, tenant_id, job_id, user_id, rating, reason, comment),
    )
    return _present_feedback_row(row)


def get_feedback_map(
    conn: Any, tenant_id: str, user_id: str, job_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """批量查询当前用户对一批问答任务的反馈状态。"""
    if not job_ids:
        return {}
    rows = fetch_all(
        conn,
        "SELECT id,job_id,user_id,rating,reason,comment,updated_at "
        "FROM knowledge_feedback WHERE tenant_id=%s AND user_id=%s AND job_id=ANY(%s)",
        (tenant_id, user_id, list(job_ids)),
    )
    return {row["job_id"]: _present_feedback_row(row) for row in rows}


def list_gap_source_jobs(conn: Any, tenant_id: str, limit: int = 1000) -> list[dict[str, Any]]:
    """拉取已完成知识问答任务并聚合未解决反馈统计，供缺口聚类分析。"""
    return fetch_all(
        conn,
        "SELECT j.id,j.tenant_id,j.owner_id,j.node_id,j.kind,j.question,j.input_level,"
        "j.conversation_id,j.state,j.result,j.sources,j.created_at,"
        "COALESCE(fb.unhelpful_count, 0) AS unhelpful_count,"
        "COALESCE(fb.helpful_count, 0) AS helpful_count,"
        "COALESCE(fb.reasons, ARRAY[]::text[]) AS reasons "
        "FROM jobs j LEFT JOIN ("
        "SELECT job_id,"
        "COUNT(*) FILTER (WHERE rating='unhelpful') AS unhelpful_count,"
        "COUNT(*) FILTER (WHERE rating='helpful') AS helpful_count,"
        "ARRAY_AGG(DISTINCT reason) FILTER (WHERE rating='unhelpful' AND reason <> '') AS reasons "
        "FROM knowledge_feedback WHERE tenant_id=%s GROUP BY job_id"
        ") fb ON fb.job_id = j.id "
        "WHERE j.tenant_id=%s AND j.kind='ask' AND j.state='completed' "
        "ORDER BY j.created_at DESC, j.id DESC LIMIT %s",
        (tenant_id, tenant_id, limit),
    )


def list_gap_resolutions(conn: Any, tenant_id: str) -> dict[str, dict[str, Any]]:
    """查询租户下全部知识缺口的运营处理记录，并关联更新人显示名与登录名。"""
    rows = fetch_all(
        conn,
        "SELECT r.id,r.tenant_id,r.question_fingerprint,r.status,r.linked_document_id,r.note,"
        "r.updated_by,u.display_name AS updated_by_name,u.username AS updated_by_username,r.updated_at "
        "FROM knowledge_gap_resolutions r "
        "LEFT JOIN users u ON (u.tenant_id, u.id) = (r.tenant_id, r.updated_by) "
        "WHERE r.tenant_id=%s",
        (tenant_id,),
    )
    return {row["question_fingerprint"]: dict(row) for row in rows}


def upsert_gap_resolution(
    conn: Any,
    *,
    tenant_id: str,
    fingerprint: str,
    status: str,
    linked_document_id: str,
    note: str,
    updated_by: str,
) -> dict[str, Any]:
    """写入或更新指定问题指纹的知识缺口治理状态与关联文档。"""
    gid = "gap_" + secrets.token_hex(12)
    row = fetch_one(
        conn,
        "WITH upserted AS ("
        "INSERT INTO knowledge_gap_resolutions(id,tenant_id,question_fingerprint,status,linked_document_id,note,updated_by) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (tenant_id, question_fingerprint) DO UPDATE SET "
        "status=EXCLUDED.status, linked_document_id=EXCLUDED.linked_document_id, "
        "note=EXCLUDED.note, updated_by=EXCLUDED.updated_by, updated_at=now() "
        "RETURNING id,tenant_id,question_fingerprint,status,linked_document_id,note,updated_by,updated_at"
        ") "
        "SELECT r.*, u.display_name AS updated_by_name, u.username AS updated_by_username "
        "FROM upserted r LEFT JOIN users u ON (u.tenant_id, u.id) = (r.tenant_id, r.updated_by)",
        (gid, tenant_id, fingerprint, status, linked_document_id, note, updated_by),
    )
    return dict(row)
