"""调研 Host 持久化：Thread/Mission/Run/Message/Inbox/Delivery/Check/Acceptance/账本 SQL。"""

from __future__ import annotations

import secrets
from typing import Any

from taozhi.infrastructure.persistence.database import as_jsonb, fetch_all, fetch_one


def new_id(prefix: str) -> str:
    """生成带业务前缀的稳定编号。"""
    return f"{prefix}_{secrets.token_hex(12)}"


class ResearchHostRepository:
    """调研 Host 全部表的显式 SQL 访问；调用方负责事务边界。"""

    def new_id(self, prefix: str) -> str:
        """生成业务编号。"""
        return new_id(prefix)

    def create_thread(
        self,
        conn: Any,
        *,
        thread_id: str,
        kind: str,
        tenant_id: str,
        user_id: str,
        conversation_id: str,
        mission_id: str | None,
        title: str = "",
    ) -> dict:
        """幂等创建线程；同 id 已存在时返回原行。"""
        return fetch_one(
            conn,
            """
            INSERT INTO research_threads
                (id, kind, tenant_id, user_id, conversation_id, mission_id, title)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO NOTHING
            RETURNING *
            """,
            (thread_id, kind, tenant_id, user_id, conversation_id, mission_id, title),
        ) or fetch_one(conn, "SELECT * FROM research_threads WHERE id=%s", (thread_id,))

    def get_thread(self, conn: Any, thread_id: str) -> dict | None:
        """读取线程。"""
        return fetch_one(conn, "SELECT * FROM research_threads WHERE id=%s", (thread_id,))

    def router_thread_for_conversation(
        self, conn: Any, tenant_id: str, user_id: str, conversation_id: str
    ) -> dict | None:
        """读取会话的 Router 线程。"""
        return fetch_one(
            conn,
            "SELECT * FROM research_threads WHERE tenant_id=%s AND user_id=%s "
            "AND conversation_id=%s AND kind='router' ORDER BY created_at LIMIT 1",
            (tenant_id, user_id, conversation_id),
        )

    def close_thread(self, conn: Any, thread_id: str) -> None:
        """关闭线程。"""
        conn.execute(
            "UPDATE research_threads SET status='closed', updated_at=now() WHERE id=%s",
            (thread_id,),
        )

    def create_mission(
        self,
        conn: Any,
        *,
        mission_id: str,
        router_thread_id: str,
        conversation_id: str,
        tenant_id: str,
        owner_id: str,
        title: str,
        original_request: str,
        authorization: dict,
        policy: dict,
        mandate_scope: str = "",
        parent_mission_id: str | None = None,
    ) -> dict:
        """创建 Mission；同 id 已存在时返回原行。"""
        return fetch_one(
            conn,
            """
            INSERT INTO research_missions
                (id, router_thread_id, conversation_id, tenant_id, owner_id, title,
                 original_request, authorization_refs, policy, mandate_scope, parent_mission_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO NOTHING
            RETURNING *
            """,
            (
                mission_id,
                router_thread_id,
                conversation_id,
                tenant_id,
                owner_id,
                title,
                original_request,
                as_jsonb(authorization),
                as_jsonb(policy),
                mandate_scope,
                parent_mission_id,
            ),
        ) or fetch_one(conn, "SELECT * FROM research_missions WHERE id=%s", (mission_id,))

    def get_mission(self, conn: Any, mission_id: str, *, for_update: bool = False) -> dict | None:
        """读取 Mission；for_update 时加行锁。"""
        suffix = " FOR UPDATE" if for_update else ""
        return fetch_one(
            conn, f"SELECT * FROM research_missions WHERE id=%s{suffix}", (mission_id,)
        )

    def list_missions(
        self,
        conn: Any,
        *,
        tenant_id: str,
        owner_id: str,
        conversation_id: str | None = None,
        include_stopped: bool = True,
    ) -> list[dict]:
        """列出用户可见 Mission。"""
        clauses = ["tenant_id=%s", "owner_id=%s"]
        params: list[Any] = [tenant_id, owner_id]
        if conversation_id:
            clauses.append("conversation_id=%s")
            params.append(conversation_id)
        if not include_stopped:
            clauses.append("status<>'stopped'")
        return fetch_all(
            conn,
            "SELECT * FROM research_missions WHERE "
            + " AND ".join(clauses)
            + " ORDER BY created_at DESC, id DESC",
            tuple(params),
        )

    def update_mission(
        self,
        conn: Any,
        mission_id: str,
        *,
        status: str | None = None,
        mandate_scope: str | None = None,
        authorization_refs: dict | None = None,
    ) -> dict | None:
        """更新 Mission 可变态并维护终态时间与授权状态。"""
        fields = ["updated_at=now()"]
        params: list[Any] = []
        if status is not None:
            fields.append("status=%s")
            params.append(status)
            if status == "completed":
                fields.append("completed_at=now()")
            elif status == "stopped":
                fields.append("stopped_at=now()")
            elif status == "active":
                fields.append("completed_at=NULL")
                fields.append("stopped_at=NULL")
        if mandate_scope is not None:
            fields.append("mandate_scope=%s")
            params.append(mandate_scope)
        if authorization_refs is not None:
            fields.append("authorization_refs=%s")
            params.append(as_jsonb(authorization_refs))
        params.append(mission_id)
        return fetch_one(
            conn,
            f"UPDATE research_missions SET {', '.join(fields)} WHERE id=%s RETURNING *",
            tuple(params),
        )

    def create_run(
        self, conn: Any, *, run_id: str, thread_id: str, mission_id: str | None, request: dict
    ) -> dict:
        """创建或读取同身份的 Run（admission 幂等）。"""
        existing = self.get_run(conn, run_id)
        if existing is not None:
            if existing["request"] != request:
                raise ValueError("Run 身份已存在且请求内容不同")
            return existing
        return fetch_one(
            conn,
            """
            INSERT INTO research_runs (id, thread_id, mission_id, request)
            VALUES (%s,%s,%s,%s) RETURNING *
            """,
            (run_id, thread_id, mission_id, as_jsonb(request)),
        )

    def get_run(self, conn: Any, run_id: str, *, for_update: bool = False) -> dict | None:
        """读取 Run。"""
        suffix = " FOR UPDATE" if for_update else ""
        return fetch_one(conn, f"SELECT * FROM research_runs WHERE id=%s{suffix}", (run_id,))

    def list_runs(
        self,
        conn: Any,
        *,
        mission_id: str | None = None,
        thread_id: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """按 Mission 或线程列出 Run。"""
        if mission_id:
            return fetch_all(
                conn,
                "SELECT * FROM research_runs WHERE mission_id=%s ORDER BY created_at DESC LIMIT %s",
                (mission_id, limit),
            )
        return fetch_all(
            conn,
            "SELECT * FROM research_runs WHERE thread_id=%s ORDER BY created_at DESC LIMIT %s",
            (thread_id, limit),
        )

    def transition_run(
        self,
        conn: Any,
        run_id: str,
        *,
        phase: str,
        attempt: int | None = None,
        job_id: str | None = None,
        error: str | None = None,
        recovery: dict | None = None,
    ) -> dict | None:
        """推进 Run 状态并写入时间戳。"""
        fields = ["phase=%s"]
        params: list[Any] = [phase]
        if phase == "running":
            fields.append("started_at=COALESCE(started_at, now())")
        if phase in ("succeeded", "error", "timeout", "cancelled"):
            fields.append("finished_at=now()")
        if attempt is not None:
            fields.append("attempt=%s")
            params.append(attempt)
        if job_id is not None:
            fields.append("job_id=%s")
            params.append(job_id)
        if error is not None:
            fields.append("error=%s")
            params.append(error)
        if recovery is not None:
            fields.append("recovery=%s")
            params.append(as_jsonb(recovery))
        params.append(run_id)
        return fetch_one(
            conn,
            f"UPDATE research_runs SET {', '.join(fields)} WHERE id=%s RETURNING *",
            tuple(params),
        )

    def queued_runs(self, conn: Any, limit: int = 50) -> list[dict]:
        """读取排队中的 Run（Run admission 对账）。"""
        return fetch_all(
            conn,
            "SELECT * FROM research_runs WHERE phase='queued' ORDER BY created_at, id LIMIT %s",
            (limit,),
        )

    def set_run_result(self, conn: Any, run_id: str, result: dict) -> dict | None:
        """写入 Run 的真实执行结果快照。"""
        return fetch_one(
            conn,
            "UPDATE research_runs SET result=%s WHERE id=%s RETURNING *",
            (as_jsonb(result), run_id),
        )

    def insert_message(
        self,
        conn: Any,
        *,
        message_id: str,
        tenant_id: str,
        source: str,
        source_event_id: str,
        event_version: str,
        target_thread_id: str,
        target_mission_id: str | None,
        purpose: str,
        content: str,
        evidence: list[dict] | None = None,
    ) -> dict:
        """写入消息信封；同 id 不同内容拒绝。"""
        existing = fetch_one(conn, "SELECT * FROM research_messages WHERE id=%s", (message_id,))
        if existing is not None:
            if (
                existing["source"],
                existing["source_event_id"],
                existing["event_version"],
                existing["target_thread_id"],
                existing["content"],
            ) != (source, source_event_id, event_version, target_thread_id, content):
                raise ValueError("消息身份已存在且内容不同")
            return existing
        return fetch_one(
            conn,
            """
            INSERT INTO research_messages
                (id, tenant_id, source, source_event_id, event_version, target_thread_id,
                 target_mission_id, purpose, content, evidence)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
            """,
            (
                message_id,
                tenant_id,
                source,
                source_event_id,
                event_version,
                target_thread_id,
                target_mission_id,
                purpose,
                content,
                as_jsonb(evidence or []),
            ),
        )

    def get_message(self, conn: Any, message_id: str) -> dict | None:
        """读取消息原文。"""
        return fetch_one(conn, "SELECT * FROM research_messages WHERE id=%s", (message_id,))

    def mark_message_routed(self, conn: Any, message_id: str, wakeup_id: str) -> dict | None:
        """标记消息已持久入队并写入唤醒身份。"""
        return fetch_one(
            conn,
            "UPDATE research_messages SET routing_status='routed', wakeup_id=%s, "
            "wakeup_finished=false WHERE id=%s RETURNING *",
            (wakeup_id, message_id),
        )

    def mark_wakeup_finished(self, conn: Any, message_id: str) -> None:
        """标记消息唤醒已完成。"""
        conn.execute("UPDATE research_messages SET wakeup_finished=true WHERE id=%s", (message_id,))

    def list_messages(
        self,
        conn: Any,
        *,
        target_mission_id: str | None = None,
        target_thread_id: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        """按 Mission 或线程列出消息。"""
        if target_mission_id:
            return fetch_all(
                conn,
                "SELECT * FROM research_messages WHERE target_mission_id=%s "
                "ORDER BY created_at, id LIMIT %s",
                (target_mission_id, limit),
            )
        return fetch_all(
            conn,
            "SELECT * FROM research_messages WHERE target_thread_id=%s "
            "ORDER BY created_at, id LIMIT %s",
            (target_thread_id, limit),
        )

    def enqueue_inbox(self, conn: Any, *, thread_id: str, message_id: str) -> dict:
        """把消息放入 Worker 收件箱（幂等）。"""
        return fetch_one(
            conn,
            """
            INSERT INTO research_inbox (thread_id, message_id)
            VALUES (%s,%s)
            ON CONFLICT (thread_id, message_id) DO NOTHING
            RETURNING *
            """,
            (thread_id, message_id),
        ) or fetch_one(
            conn,
            "SELECT * FROM research_inbox WHERE thread_id=%s AND message_id=%s",
            (thread_id, message_id),
        )

    def claim_inbox(self, conn: Any, *, thread_id: str, run_id: str, limit: int = 20) -> list[dict]:
        """原子认领线程待消费消息并绑定 Run。"""
        return fetch_all(
            conn,
            """
            WITH picked AS (
                SELECT id FROM research_inbox
                WHERE thread_id=%s AND status='pending'
                ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED
            )
            UPDATE research_inbox i SET status='claimed', run_id=%s, claimed_at=now()
            FROM picked WHERE i.id=picked.id
            RETURNING i.*
            """,
            (thread_id, limit, run_id),
        )

    def mark_inbox_injected(self, conn: Any, *, run_id: str) -> None:
        """把某 Run 认领的消息标记为已注入模型上下文。"""
        conn.execute(
            "UPDATE research_inbox SET status='injected', consumed_at=now() "
            "WHERE run_id=%s AND status='claimed'",
            (run_id,),
        )

    def reclaim_stale_inbox(self, conn: Any, *, run_id: str) -> int:
        """把租约超时重投 Run 上一次未注入完的 claimed 消息退回 pending，避免丢失用户干预。"""
        cursor = conn.execute(
            "UPDATE research_inbox SET status='pending', run_id=NULL, claimed_at=NULL "
            "WHERE run_id=%s AND status='claimed'",
            (run_id,),
        )
        return int(cursor.rowcount or 0)

    def has_pending_inbox(self, conn: Any, *, thread_id: str) -> bool:
        """检查 Worker 线程是否仍有尚未消费的 pending 收件箱消息。"""
        row = fetch_one(
            conn,
            "SELECT 1 AS hit FROM research_inbox WHERE thread_id=%s AND status='pending' LIMIT 1",
            (thread_id,),
        )
        return bool(row)

    def save_run_recovery(self, conn: Any, run_id: str, snapshot: dict) -> None:
        """持久化当前 Run 的增量恢复快照供租约重投使用。"""
        conn.execute(
            "UPDATE research_runs SET recovery=%s WHERE id=%s",
            (as_jsonb(snapshot), run_id),
        )

    def record_model_call(self, conn: Any, job: dict, role: str, event: dict) -> None:
        """把一次调研模型端点尝试写入 model_calls 账本。"""
        conn.execute(
            "INSERT INTO model_calls(tenant_id,job_id,role,elapsed_ms,prompt_tokens,"
            "completion_tokens,outcome,created_at) "
            "SELECT tenant_id,id,%s,%s,%s,%s,%s,to_timestamp(%s) FROM jobs "
            "WHERE tenant_id=%s AND id=%s AND kind='research' AND run_version=%s",
            (
                role,
                event["latency_ms"],
                event.get("prompt_tokens", 0),
                event.get("completion_tokens", 0),
                event["outcome"],
                event["started_at"],
                job["tenant_id"],
                job["id"],
                job["run_version"],
            ),
        )

    def insert_delivery(self, conn: Any, **fields: Any) -> dict:
        """写入一条交付记录。"""
        keys = (
            "id",
            "mission_id",
            "run_id",
            "revision",
            "status",
            "summary",
            "report_text",
            "report_sha256",
            "self_check",
            "question_id",
        )
        values = [fields.get(key) for key in keys]
        values[8] = as_jsonb(fields.get("self_check") or [])
        return fetch_one(
            conn,
            "INSERT INTO research_deliveries (id, mission_id, run_id, revision, status, summary, "
            "report_text, report_sha256, self_check, question_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            tuple(values),
        )

    def latest_delivery(
        self, conn: Any, mission_id: str, *, for_update: bool = False
    ) -> dict | None:
        """读取 Mission 最新交付。"""
        suffix = " FOR UPDATE" if for_update else ""
        return fetch_one(
            conn,
            "SELECT * FROM research_deliveries WHERE mission_id=%s "
            "ORDER BY created_at DESC, id DESC LIMIT 1" + suffix,
            (mission_id,),
        )

    def get_delivery(self, conn: Any, delivery_id: str) -> dict | None:
        """读取指定交付。"""
        return fetch_one(conn, "SELECT * FROM research_deliveries WHERE id=%s", (delivery_id,))

    def insert_check(self, conn: Any, **fields: Any) -> dict:
        """写入检查回执。"""
        return fetch_one(
            conn,
            "INSERT INTO research_checks (id, mission_id, run_id, check_type, subject, outcome, "
            "coverage, evidence, measurement_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (
                fields["id"],
                fields["mission_id"],
                fields.get("run_id"),
                fields["check_type"],
                fields.get("subject", ""),
                fields["outcome"],
                as_jsonb(fields.get("coverage") or {}),
                as_jsonb(fields.get("evidence") or []),
                fields.get("measurement_version", ""),
            ),
        )

    def list_checks(self, conn: Any, mission_id: str, *, run_id: str | None = None) -> list[dict]:
        """列出 Mission 检查回执；传 run_id 时只返回该 Run 的检查。"""
        if run_id:
            return fetch_all(
                conn,
                "SELECT * FROM research_checks WHERE mission_id=%s AND run_id=%s "
                "ORDER BY created_at DESC",
                (mission_id, run_id),
            )
        return fetch_all(
            conn,
            "SELECT * FROM research_checks WHERE mission_id=%s ORDER BY created_at DESC",
            (mission_id,),
        )

    def insert_acceptance(self, conn: Any, **fields: Any) -> dict:
        """写入独立验收回执。"""
        return fetch_one(
            conn,
            "INSERT INTO research_acceptances (id, mission_id, delivery_id, delivery_revision, "
            "reviewer_role, outcome, checks, evidence) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (
                fields["id"],
                fields["mission_id"],
                fields["delivery_id"],
                fields["delivery_revision"],
                fields.get("reviewer_role", "independent_acceptance"),
                fields["outcome"],
                as_jsonb(fields.get("checks") or []),
                as_jsonb(fields.get("evidence") or []),
            ),
        )

    def latest_acceptance(self, conn: Any, delivery_id: str) -> dict | None:
        """读取交付的最新验收回执。"""
        return fetch_one(
            conn,
            "SELECT * FROM research_acceptances WHERE delivery_id=%s "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (delivery_id,),
        )

    def insert_operation(self, conn: Any, **fields: Any) -> dict:
        """写入一条工具操作账本。"""
        return fetch_one(
            conn,
            "INSERT INTO research_operations (id, mission_id, run_id, operation_type, tool_name, "
            "request_sha256, arguments, outcome, data_count, result_ref, source_urls) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (
                fields["id"],
                fields["mission_id"],
                fields["run_id"],
                fields.get("operation_type", "tool"),
                fields["tool_name"],
                fields.get("request_sha256", ""),
                as_jsonb(fields.get("arguments") or {}),
                fields.get("outcome", ""),
                int(fields.get("data_count") or 0),
                fields.get("result_ref", ""),
                as_jsonb(fields.get("source_urls") or []),
            ),
        )

    def list_operations(self, conn: Any, mission_id: str, limit: int = 200) -> list[dict]:
        """列出 Mission 的工具操作账本。"""
        return fetch_all(
            conn,
            "SELECT * FROM research_operations WHERE mission_id=%s "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (mission_id, limit),
        )

    def list_evidence(self, conn: Any, mission_id: str, limit: int = 200) -> list[dict]:
        """列出 Mission 证据账本。"""
        return fetch_all(
            conn,
            "SELECT * FROM research_evidence WHERE mission_id=%s "
            "ORDER BY created_at DESC, evidence_id DESC LIMIT %s",
            (mission_id, limit),
        )

    def upsert_evidence(self, conn: Any, **fields: Any) -> dict:
        """写入/更新证据账本；若同一 evidence_id 已属其他 Mission，则按 run_id 命名空间隔离避免覆盖。"""
        ev_id = str(fields["evidence_id"])
        existing = fetch_one(
            conn, "SELECT mission_id FROM research_evidence WHERE evidence_id=%s", (ev_id,)
        )
        if existing is not None and str(existing["mission_id"]) != str(fields["mission_id"]):
            prefix = str(fields.get("run_id") or fields["mission_id"])
            ev_id = f"{prefix}:{ev_id}"
        return fetch_one(
            conn,
            "INSERT INTO research_evidence (evidence_id, mission_id, run_id, operation_id, channel, "
            "status, summary, key_metrics, gaps) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (evidence_id) DO UPDATE SET summary=EXCLUDED.summary, "
            "status=EXCLUDED.status, key_metrics=EXCLUDED.key_metrics, gaps=EXCLUDED.gaps "
            "RETURNING *",
            (
                ev_id,
                fields["mission_id"],
                fields.get("run_id"),
                fields.get("operation_id"),
                fields.get("channel", ""),
                fields.get("status", ""),
                fields.get("summary", ""),
                as_jsonb(fields.get("key_metrics") or []),
                as_jsonb(fields.get("gaps") or []),
            ),
        )

    def active_user_id(self, conn: Any, tenant_code: str, username: str) -> str | None:
        """按租户编码与登录名读取启用中的个人账号编号（评测等可信调用方使用）。"""
        row = fetch_one(
            conn,
            "SELECT u.id FROM users u JOIN tenants t ON t.id = u.tenant_id "
            "WHERE t.code=%s AND t.enabled AND u.username=%s AND u.active "
            "ORDER BY u.created_at LIMIT 1",
            (tenant_code, username),
        )
        return str(row["id"]) if row else None

    def latest_input_decision(self, conn: Any, source_message_id: str) -> dict | None:
        """读取一条输入的最新 Router 决定。"""
        return fetch_one(
            conn,
            "SELECT decision, mission_id FROM research_input_decisions "
            "WHERE source_message_id=%s ORDER BY created_at DESC, id DESC LIMIT 1",
            (source_message_id,),
        )

    def insert_input_decision(self, conn: Any, **fields: Any) -> dict:
        """写入 Router 输入处理决定。"""
        return fetch_one(
            conn,
            "INSERT INTO research_input_decisions (id, tenant_id, conversation_id, source_message_id, "
            "decision, mission_id, scope, reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (
                fields["id"],
                fields["tenant_id"],
                fields["conversation_id"],
                fields["source_message_id"],
                fields["decision"],
                fields.get("mission_id"),
                fields.get("scope", ""),
                fields.get("reason", ""),
            ),
        )

    def append_event(
        self,
        conn: Any,
        *,
        tenant_id: str,
        thread_id: str,
        run_id: str | None,
        event_type: str,
        payload: dict,
    ) -> dict:
        """追加一条线程事件供 SSE 消费。"""
        return fetch_one(
            conn,
            "INSERT INTO research_events (tenant_id, thread_id, run_id, event_type, payload) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING id, event_type, payload, created_at",
            (tenant_id, thread_id, run_id, event_type, as_jsonb(payload)),
        )

    def list_events(
        self, conn: Any, thread_id: str, after_id: int = 0, limit: int = 200
    ) -> list[dict]:
        """按游标读取线程事件。"""
        return fetch_all(
            conn,
            "SELECT id, tenant_id, thread_id, run_id, event_type, payload, created_at "
            "FROM research_events WHERE thread_id=%s AND id>%s ORDER BY id LIMIT %s",
            (thread_id, after_id, limit),
        )
