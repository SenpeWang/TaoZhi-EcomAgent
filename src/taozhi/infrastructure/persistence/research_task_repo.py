"""调研任务板（子任务）持久化：research_subtasks 等表的 SQL 访问。"""

from __future__ import annotations

import uuid
from typing import Any

from taozhi.infrastructure.persistence.database import as_jsonb, fetch_all, fetch_one


def create_tasks(
    conn: Any, *, tenant_id: str, job_id: str, run_version: int, briefs: list[dict]
) -> list[dict]:
    """按任务板简报批量写入全局唯一主键的子任务行并返回持久化结果。"""
    rows = []
    for index, brief in enumerate(briefs):
        task_key = str(brief.get("task_id") or f"sub_{index}")
        row = fetch_one(
            conn,
            """
            INSERT INTO research_subtasks
                (id, tenant_id, job_id, run_version, task_key, role, status, owner_agent, brief, write_scopes)
            VALUES (%s,%s,%s,%s,%s,%s,'ready',%s,%s,%s)
            ON CONFLICT (job_id, run_version, task_key) DO UPDATE
                SET role=EXCLUDED.role, brief=EXCLUDED.brief
            RETURNING *
            """,
            (
                f"sub_{uuid.uuid4().hex[:20]}",
                tenant_id,
                job_id,
                run_version,
                task_key,
                str(brief.get("role") or "research.market_intelligence"),
                brief.get("owner_agent"),
                as_jsonb(brief),
                as_jsonb(brief.get("write_scopes") or []),
            ),
        )
        if row is not None:
            rows.append(row)
    return rows


def find_task(conn: Any, *, job_id: str, run_version: int, task_key: str) -> dict | None:
    """按任务键读取指定执行版本的子任务。"""
    return fetch_one(
        conn,
        "SELECT * FROM research_subtasks WHERE job_id=%s AND run_version=%s AND task_key=%s",
        (job_id, run_version, task_key),
    )


def claim_task(conn: Any, task_id: str, owner_agent: str) -> dict | None:
    """认领子任务并置为 running。"""
    return fetch_one(
        conn,
        """
        UPDATE research_subtasks
        SET status='running', owner_agent=%s, started_at=now(), revision=revision+1
        WHERE id=%s AND status='ready'
        RETURNING *
        """,
        (owner_agent, task_id),
    )


def finish_task(
    conn: Any, task_id: str, *, status: str, result: Any = None, error: str = ""
) -> dict | None:
    """写入子任务终态与结果。"""
    return fetch_one(
        conn,
        """
        UPDATE research_subtasks
        SET status=%s, result=%s, error=%s, finished_at=now(), revision=revision+1
        WHERE id=%s
        RETURNING *
        """,
        (status, as_jsonb(result) if result is not None else None, error, task_id),
    )


def cancel_incomplete(conn: Any, *, job_id: str, run_version: int) -> int:
    """取消本次执行仍未结束的子任务。"""
    cursor = conn.execute(
        "UPDATE research_subtasks SET status='cancelled', finished_at=now() "
        "WHERE job_id=%s AND run_version=%s AND status IN ('ready','running')",
        (job_id, run_version),
    )
    return int(cursor.rowcount or 0)


def list_tasks(conn: Any, *, tenant_id: str, job_id: str, run_version: int) -> list[dict]:
    """列出本次执行的子任务板。"""
    return fetch_all(
        conn,
        "SELECT * FROM research_subtasks WHERE tenant_id=%s AND job_id=%s AND run_version=%s "
        "ORDER BY created_at, id",
        (tenant_id, job_id, run_version),
    )


def find_completed_artifact(
    conn: Any, *, tenant_id: str, job_id: str, signature: str
) -> dict[str, Any] | None:
    """按步骤签名查找同一调研任务已完成的最新步骤工件（支持跨 run_version 断点复用）。"""
    row = fetch_one(
        conn,
        """
        SELECT result
        FROM research_subtasks
        WHERE tenant_id=%s
          AND job_id=%s
          AND status='done'
          AND result->'step_artifact'->>'signature'=%s
        ORDER BY run_version DESC, finished_at DESC NULLS LAST, id DESC
        LIMIT 1
        """,
        (tenant_id, job_id, signature),
    )
    if not row:
        return None
    result = row.get("result")
    if not isinstance(result, dict):
        return None
    artifact = result.get("step_artifact")
    return dict(artifact) if isinstance(artifact, dict) else None
