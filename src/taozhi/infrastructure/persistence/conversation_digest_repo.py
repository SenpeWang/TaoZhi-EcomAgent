"""会话摘要持久化：按租户、用户与会话唯一。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from taozhi.infrastructure.persistence.database import as_jsonb, fetch_one


def load(conn: Any, *, tenant_id: str, owner_id: str, conversation_id: str) -> dict | None:
    """读取会话摘要；不存在时返回 None。"""
    row = fetch_one(
        conn,
        "SELECT digest FROM conversation_digests "
        "WHERE tenant_id=%s AND owner_id=%s AND conversation_id=%s",
        (tenant_id, owner_id, conversation_id),
    )
    return dict(row["digest"] or {}) if row else None


def upsert(
    conn: Any,
    *,
    tenant_id: str,
    owner_id: str,
    conversation_id: str,
    digest: dict,
    covered_job_ids: Sequence[str],
) -> None:
    """覆盖式写入会话摘要与已覆盖任务编号。"""
    conn.execute(
        "INSERT INTO conversation_digests(tenant_id,owner_id,conversation_id,digest,covered_job_ids) "
        "VALUES(%s,%s,%s,%s,%s) ON CONFLICT (tenant_id,owner_id,conversation_id) DO UPDATE "
        "SET digest=EXCLUDED.digest, covered_job_ids=EXCLUDED.covered_job_ids, updated_at=now()",
        (tenant_id, owner_id, conversation_id, as_jsonb(digest), list(covered_job_ids)),
    )
