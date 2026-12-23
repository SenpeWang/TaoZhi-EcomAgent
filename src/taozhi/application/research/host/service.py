"""调研 Host 用例服务：消息入口、Router Run、Mission/Worker 生命周期与查询。"""

from __future__ import annotations

from typing import Any

from taozhi.domain.entities import Principal
from taozhi.domain.entry_gateway import EntryPlan
from taozhi.domain.errors import Denied
from taozhi.domain.research_host import (
    MessageEnvelope,
    MessagePurpose,
    MissionPolicy,
    MissionStatus,
    RunPhase,
    mission_transition_allowed,
    truncate_message_content,
)

from .router import decide_router_action, decision_from_entry_plan, routing_question


def _load_principal(store: Any, conn: Any, user_id: str) -> Principal:
    """按用户编号加载权限主体。"""
    return store.access.load_principal(conn, user_id)


def _job_node(p: Principal) -> str:
    """返回提交后台任务使用的组织节点（公司根节点）。"""
    return p.root or next(iter(p.nodes), "")


def _enqueue_job(
    conn: Any,
    store: Any,
    p: Principal,
    *,
    payload: dict,
    question: str,
    conversation_id: str,
    key: str,
) -> dict:
    """在调用方事务内为 Run 入队一个 research 后台任务并绑定 job_id。"""
    level = 3 if p.superuser else (2 if p.leader else 1)
    return store.job_repo.create_job(
        conn,
        p,
        "research",
        _job_node(p),
        payload,
        question=question,
        level=level,
        key=key,
        conversation_id=conversation_id,
    )


def _ensure_router_thread(conn: Any, store: Any, p: Principal, conversation_id: str) -> dict:
    """读取或创建会话的 Router 线程。"""
    thread = store.research_host.router_thread_for_conversation(
        conn, p.tenant_id, p.id, conversation_id
    )
    if thread is not None:
        return thread
    thread_id = store.research_host.new_id("rthread")
    thread = store.research_host.create_thread(
        conn,
        thread_id=thread_id,
        kind="router",
        tenant_id=p.tenant_id,
        user_id=p.id,
        conversation_id=conversation_id,
        mission_id=None,
        title="调研会话",
    )
    if thread is None:
        raise Denied("会话线程创建失败", "INTERNAL", 500)
    return thread


def _create_message(
    conn: Any,
    store: Any,
    *,
    tenant_id: str,
    source: str,
    source_event_id: str,
    event_version: str,
    target_thread_id: str,
    target_mission_id: str | None,
    purpose: MessagePurpose,
    content: str,
    evidence: list[dict] | None = None,
) -> dict:
    """写入消息信封并返回持久行。"""
    envelope = MessageEnvelope(
        source=source,
        source_event_id=source_event_id,
        event_version=event_version,
        target_thread_id=target_thread_id,
        target_mission_id=target_mission_id,
        purpose=purpose,
        content=content,
        evidence=tuple(evidence or ()),
    )
    return store.research_host.insert_message(
        conn,
        message_id=envelope.id,
        tenant_id=tenant_id,
        source=source,
        source_event_id=source_event_id,
        event_version=event_version,
        target_thread_id=target_thread_id,
        target_mission_id=target_mission_id,
        purpose=purpose.value,
        content=content,
        evidence=evidence or [],
    )


def _create_worker_run(
    conn: Any, store: Any, p: Principal, *, mission: dict, thread_id: str, request: dict
) -> dict:
    """创建 Worker Run 并入队后台任务（Run admission 与 job outbox 同事务）。"""
    run_id = store.research_host.new_id("run")
    run = store.research_host.create_run(
        conn, run_id=run_id, thread_id=thread_id, mission_id=mission["id"], request=request
    )
    job = _enqueue_job(
        conn,
        store,
        p,
        payload={
            "run_kind": "worker",
            "run_id": run_id,
            "thread_id": thread_id,
            "mission_id": mission["id"],
        },
        question=mission["original_request"],
        conversation_id=mission["conversation_id"],
        key=f"research-run:{run_id}",
    )
    store.research_host.transition_run(
        conn, run_id, phase=RunPhase.SUBMITTED.value, job_id=job["id"]
    )
    store.research_host.append_event(
        conn,
        tenant_id=mission["tenant_id"],
        thread_id=thread_id,
        run_id=run_id,
        event_type="run_state",
        payload={"run_id": run_id, "phase": RunPhase.SUBMITTED.value},
    )
    return run


def submit_user_message(
    store: Any,
    p: Principal,
    *,
    conversation_id: str,
    content: str,
    request_id: str,
    entry_plan: dict[str, Any] | None = None,
) -> dict:
    """接收用户消息，创建 Router 线程与 Router Run 并返回路由身份。"""
    text = content.strip()
    if not text:
        raise Denied("请输入调研问题", "INVALID_INPUT", 422)
    text, _ = truncate_message_content(text)
    conversation = conversation_id.strip() or store.research_host.new_id("conv")
    with store.connection() as conn:
        thread = _ensure_router_thread(conn, store, p, conversation)
        try:
            message = _create_message(
                conn,
                store,
                tenant_id=p.tenant_id,
                source="user",
                source_event_id=request_id or store.research_host.new_id("req"),
                event_version="1",
                target_thread_id=thread["id"],
                target_mission_id=None,
                purpose=MessagePurpose.USER_REQUEST,
                content=text,
            )
        except ValueError as exc:
            raise Denied("同一幂等标识对应不同内容", "IDEMPOTENCY_CONFLICT", 409) from exc
        request: dict[str, Any] = {
            "message_id": message["id"],
            "conversation_id": conversation,
            "content": text,
        }
        if entry_plan is not None:
            request["entry_plan"] = entry_plan
        run_id = f"runr_{message['id'][:24]}"
        existing = store.research_host.get_run(conn, run_id)
        if existing is not None:
            if existing["request"] != request:
                raise Denied("同一幂等标识对应不同内容", "IDEMPOTENCY_CONFLICT", 409)
            return {
                "conversation_id": conversation,
                "thread_id": thread["id"],
                "run_id": run_id,
                "message_id": message["id"],
            }
        store.research_host.create_run(
            conn, run_id=run_id, thread_id=thread["id"], mission_id=None, request=request
        )
        job_payload: dict[str, Any] = {
            "run_kind": "router",
            "run_id": run_id,
            "thread_id": thread["id"],
            "conversation_id": conversation,
        }
        if entry_plan is not None:
            job_payload["entry_plan"] = entry_plan
        job = _enqueue_job(
            conn,
            store,
            p,
            payload=job_payload,
            question=text,
            conversation_id=conversation,
            key=f"research-router:{run_id}",
        )
        store.research_host.transition_run(
            conn, run_id, phase=RunPhase.SUBMITTED.value, job_id=job["id"]
        )
    return {
        "conversation_id": conversation,
        "thread_id": thread["id"],
        "run_id": run_id,
        "message_id": message["id"],
    }


def _cancel_runs(conn: Any, store: Any, mission_id: str) -> None:
    """取消 Mission 下所有排队/运行中的 Run 及其后台 Job。"""
    for run in store.research_host.list_runs(conn, mission_id=mission_id, limit=100):
        if run["phase"] not in ("queued", "submitted", "running", "interrupted"):
            continue
        store.research_host.transition_run(conn, run["id"], phase=RunPhase.CANCELLED.value)
        if run["job_id"]:
            store.job_repo.mark_job_cancelled(conn, run["job_id"])


def _apply_stop(conn: Any, store: Any, *, mission: dict, thread_id: str, run_id: str) -> None:
    """执行停止决定：Mission 终态、取消 Run、写事件。"""
    if mission["status"] == MissionStatus.ACTIVE.value:
        store.research_host.update_mission(conn, mission["id"], status=MissionStatus.STOPPED.value)
        for run in store.research_host.list_runs(conn, mission_id=mission["id"], limit=20):
            store.research_host.close_thread(conn, run["thread_id"])
        _cancel_runs(conn, store, mission["id"])
        store.research_host.append_event(
            conn,
            tenant_id=mission["tenant_id"],
            thread_id=thread_id,
            run_id=run_id,
            event_type="mission_state",
            payload={"mission_id": mission["id"], "status": MissionStatus.STOPPED.value},
        )


def _apply_assign(
    conn: Any,
    store: Any,
    p: Principal,
    *,
    decision: Any,
    conversation: str,
    router_thread_id: str,
    source_message: dict,
    run_id: str,
) -> dict:
    """创建 Mission 与 Worker 线程，把原始消息路由到 Worker 收件箱。"""
    tenant_id = p.tenant_id
    mission_id = store.research_host.new_id("mission")
    worker_thread_id = store.research_host.new_id("wthread")
    title = decision.title.strip()[:60] or decision.scope.strip()[:60] or "市场调研"
    authorization = {
        "message_id": source_message["id"],
        "principal_version": p.version,
        "original": source_message["content"],
        "confirmed": False,
    }
    policy = MissionPolicy()
    mission = store.research_host.create_mission(
        conn,
        mission_id=mission_id,
        router_thread_id=router_thread_id,
        conversation_id=conversation,
        tenant_id=tenant_id,
        owner_id=p.id,
        title=title,
        original_request=source_message["content"],
        authorization=authorization,
        policy=policy.to_dict(),
        mandate_scope=decision.scope or source_message["content"][:500],
    )
    store.research_host.create_thread(
        conn,
        thread_id=worker_thread_id,
        kind="worker",
        tenant_id=tenant_id,
        user_id=p.id,
        conversation_id=conversation,
        mission_id=mission_id,
        title=title,
    )
    routed_content = decision.standalone_query or source_message["content"]
    routed = _create_message(
        conn,
        store,
        tenant_id=tenant_id,
        source="router",
        source_event_id=source_message["id"],
        event_version="1",
        target_thread_id=worker_thread_id,
        target_mission_id=mission_id,
        purpose=MessagePurpose.USER_REQUEST,
        content=routed_content,
    )
    store.research_host.mark_message_routed(conn, routed["id"], routed["id"])
    store.research_host.enqueue_inbox(conn, thread_id=worker_thread_id, message_id=routed["id"])
    run = _create_worker_run(
        conn,
        store,
        p,
        mission=mission,
        thread_id=worker_thread_id,
        request={
            "message_ids": [routed["id"]],
            "purpose": "execute_user_request",
            "entry_route": decision.route,
        },
    )
    store.research_host.append_event(
        conn,
        tenant_id=tenant_id,
        thread_id=router_thread_id,
        run_id=run_id,
        event_type="mission_state",
        payload={
            "mission_id": mission_id,
            "status": MissionStatus.ACTIVE.value,
            "title": title,
            "worker_thread_id": worker_thread_id,
            "run_id": run["id"],
        },
    )
    return {"mission_id": mission_id, "worker_thread_id": worker_thread_id, "run_id": run["id"]}


def _apply_send(
    conn: Any,
    store: Any,
    p: Principal,
    *,
    mission: dict,
    run_id: str,
    source_message: dict,
    standalone_query: str = "",
) -> dict:
    """把追问/干预路由到原 Worker；completed 由用户重开，stopped 拒绝。"""
    if mission["status"] == MissionStatus.STOPPED.value:
        raise Denied("该调研任务已停止，不能继续", "MISSION_STOPPED", 409)
    if mission["status"] == MissionStatus.COMPLETED.value:
        if not mission_transition_allowed(
            MissionStatus.COMPLETED, MissionStatus.ACTIVE, by_user=True
        ):
            raise Denied("任务状态不允许重开", "CONFLICT", 409)
        store.research_host.update_mission(conn, mission["id"], status=MissionStatus.ACTIVE.value)
    thread = None
    for row in store.research_host.list_runs(conn, mission_id=mission["id"], limit=1):
        thread = row["thread_id"]
    if not thread:
        raise Denied("调研任务缺少 Worker 线程", "INTERNAL", 500)
    routed = _create_message(
        conn,
        store,
        tenant_id=p.tenant_id,
        source="user",
        source_event_id=source_message["id"],
        event_version="1",
        target_thread_id=thread,
        target_mission_id=mission["id"],
        purpose=MessagePurpose.USER_FOLLOWUP,
        content=standalone_query or source_message["content"],
    )
    store.research_host.mark_message_routed(conn, routed["id"], routed["id"])
    store.research_host.enqueue_inbox(conn, thread_id=thread, message_id=routed["id"])
    active = [
        row
        for row in store.research_host.list_runs(conn, mission_id=mission["id"], limit=10)
        if row["phase"] in ("queued", "submitted", "running")
    ]
    run = None
    if not active:
        run = _create_worker_run(
            conn,
            store,
            p,
            mission=mission,
            thread_id=thread,
            request={"message_ids": [routed["id"]], "purpose": "user_followup"},
        )
    store.research_host.append_event(
        conn,
        tenant_id=p.tenant_id,
        thread_id=thread,
        run_id=run_id,
        event_type="message",
        payload={
            "mission_id": mission["id"],
            "message_id": routed["id"],
            "run_id": run["id"] if run else None,
            "purpose": MessagePurpose.USER_FOLLOWUP.value,
        },
    )
    return {
        "mission_id": mission["id"],
        "worker_thread_id": thread,
        "run_id": run["id"] if run else "",
    }


def run_router_run(store: Any, job: dict, payload: dict) -> None:
    """执行 Router Run：读取输入、做出派工决定、写 InputDecision 与后续 Run。"""
    run_id = str(payload["run_id"])
    router_thread_id = str(payload["thread_id"])
    with store.connection() as conn:
        run = store.research_host.get_run(conn, run_id, for_update=True)
        if run is None or run["phase"] not in ("queued", "submitted"):
            return
        store.research_host.transition_run(
            conn, run_id, phase=RunPhase.RUNNING.value, job_id=job["id"]
        )
        thread = store.research_host.get_thread(conn, router_thread_id)
        message_id = str((run["request"] or {}).get("message_id") or "")
        source_message = store.research_host.get_message(conn, message_id) if message_id else None
        if thread is None or source_message is None:
            store.research_host.transition_run(
                conn, run_id, phase=RunPhase.ERROR.value, error="Router 输入缺失"
            )
            return
        conversation = thread["conversation_id"]
        missions = store.research_host.list_missions(
            conn,
            tenant_id=thread["tenant_id"],
            owner_id=thread["user_id"],
            conversation_id=conversation,
        )
        tenant_id = thread["tenant_id"]
        user_id = thread["user_id"]
    precomputed = EntryPlan.from_dict(
        payload.get("entry_plan") or (run["request"] or {}).get("entry_plan")
    )
    decision = (
        decision_from_entry_plan(precomputed)
        if precomputed is not None
        else decide_router_action(source_message["content"], missions)
    )
    try:
        with store.connection() as conn:
            p = _load_principal(store, conn, user_id)
            store.research_host.insert_input_decision(
                conn,
                id="dec_" + message_id,
                tenant_id=tenant_id,
                conversation_id=conversation,
                source_message_id=message_id,
                decision=decision.decision.value,
                mission_id=decision.mission_id,
                scope=decision.scope,
                reason=decision.reason,
            )
            if decision.decision.value == "stop":
                target = store.research_host.get_mission(conn, decision.mission_id, for_update=True)
                if target is not None:
                    _apply_stop(
                        conn, store, mission=target, thread_id=router_thread_id, run_id=run_id
                    )
            elif decision.decision.value == "ignore" or decision.ask:
                store.research_host.append_event(
                    conn,
                    tenant_id=tenant_id,
                    thread_id=router_thread_id,
                    run_id=run_id,
                    event_type="message",
                    payload={
                        "decision": "ignore",
                        "reason": decision.reason,
                        "question": routing_question(decision),
                    },
                )
            else:
                if decision.mission_id:
                    target = store.research_host.get_mission(
                        conn, decision.mission_id, for_update=True
                    )
                    if target is None:
                        raise Denied("目标调研任务不存在", "NOT_FOUND", 404)
                    if target["tenant_id"] != p.tenant_id or (
                        target["owner_id"] != user_id and not p.superuser
                    ):
                        raise Denied("无权访问该调研任务", "FORBIDDEN", 403)
                    _apply_send(
                        conn,
                        store,
                        p,
                        mission=target,
                        run_id=run_id,
                        source_message=source_message,
                        standalone_query=decision.standalone_query,
                    )
                else:
                    _apply_assign(
                        conn,
                        store,
                        p,
                        decision=decision,
                        conversation=conversation,
                        router_thread_id=router_thread_id,
                        source_message=source_message,
                        run_id=run_id,
                    )
            store.research_host.transition_run(conn, run_id, phase=RunPhase.SUCCEEDED.value)
            store.research_host.mark_wakeup_finished(conn, message_id)
            store.research_host.append_event(
                conn,
                tenant_id=tenant_id,
                thread_id=router_thread_id,
                run_id=run_id,
                event_type="run_state",
                payload={"run_id": run_id, "phase": RunPhase.SUCCEEDED.value},
            )
    except Exception as exc:
        with store.connection() as err_conn:
            store.research_host.transition_run(
                err_conn, run_id, phase=RunPhase.ERROR.value, error=str(exc)[:500]
            )
            store.research_host.mark_wakeup_finished(err_conn, message_id)
            store.research_host.append_event(
                err_conn,
                tenant_id=tenant_id,
                thread_id=router_thread_id,
                run_id=run_id,
                event_type="run_state",
                payload={"run_id": run_id, "phase": RunPhase.ERROR.value, "error": str(exc)[:300]},
            )
        raise


def run_research_job(store: Any, job: dict) -> None:
    """按 payload 分流 Router Run 或 Worker Run。"""
    payload = job.get("payload") or {}
    run_kind = str(payload.get("run_kind") or "")
    if run_kind == "router":
        run_router_run(store, job, payload)
        return
    if run_kind == "worker":
        from . import worker as worker_runtime

        worker_runtime.run_worker_run(store, job, payload)
        return
    raise Denied("未知的调研 Run 类型", "INVALID_INPUT", 422)


def stop_mission(store: Any, p: Principal, mission_id: str) -> dict:
    """由用户停止 Mission（终态）并取消所有执行。"""
    with store.connection() as conn:
        mission = store.research_host.get_mission(conn, mission_id, for_update=True)
        if mission is None:
            raise Denied("调研任务不存在", "NOT_FOUND", 404)
        if mission["tenant_id"] != p.tenant_id or (mission["owner_id"] != p.id and not p.superuser):
            raise Denied("无权停止该调研任务", "FORBIDDEN", 403)
        if mission["status"] == MissionStatus.COMPLETED.value:
            raise Denied("已完成的调研任务无需停止", "CONFLICT", 409)
        if mission["status"] != MissionStatus.STOPPED.value:
            _apply_stop(
                conn, store, mission=mission, thread_id=mission["router_thread_id"], run_id=""
            )
            store.access.audit(conn, p, "停止调研任务", mission_id, mission.get("tenant_id", ""), 1)
    return {"mission_id": mission_id, "status": MissionStatus.STOPPED.value}


def _mission_view(store: Any, mission: dict) -> dict:
    """组装 Mission 卡：Runs、消息、交付、检查、验收与账本摘要。"""
    with store.connection() as conn:
        runs = store.research_host.list_runs(conn, mission_id=mission["id"], limit=20)
        messages = store.research_host.list_messages(conn, target_mission_id=mission["id"])
        delivery = store.research_host.latest_delivery(conn, mission["id"])
        checks = store.research_host.list_checks(conn, mission["id"])
        operations = store.research_host.list_operations(conn, mission["id"], limit=100)
        evidence = store.research_host.list_evidence(conn, mission["id"], limit=100)
        subtasks: list[dict] = []
        for run in runs:
            if not run.get("job_id"):
                continue
            job = store.job_repo.get_job_by_id(conn, run["job_id"])
            if job is not None:
                subtasks = store.research_task_repo.list_tasks(
                    conn,
                    tenant_id=mission["tenant_id"],
                    job_id=job["id"],
                    run_version=int(job["run_version"]),
                )
                break
        acceptance = (
            store.research_host.latest_acceptance(conn, delivery["id"]) if delivery else None
        )
        return {
            "mission": mission,
            "runs": runs,
            "messages": messages,
            "delivery": delivery,
            "checks": checks,
            "acceptance": acceptance,
            "operations": operations,
            "evidence": evidence,
            "subtasks": subtasks,
        }


def list_conversations(store: Any, p: Principal) -> list[dict]:
    """按 Mission 聚合用户会话列表。"""
    with store.connection() as conn:
        missions = store.research_host.list_missions(conn, tenant_id=p.tenant_id, owner_id=p.id)
    grouped: dict[str, dict] = {}
    for mission in missions:
        title = mission["title"]
        item = grouped.setdefault(
            mission["conversation_id"],
            {
                "conversation_id": mission["conversation_id"],
                "title": title,
                "missions": 0,
                "latest_status": mission["status"],
                "updated_at": mission["updated_at"].isoformat()
                if mission.get("updated_at")
                else "",
            },
        )
        item["missions"] += 1
        if mission["status"] == MissionStatus.ACTIVE.value:
            item["latest_status"] = MissionStatus.ACTIVE.value
            item["title"] = title
    return sorted(grouped.values(), key=lambda row: row["updated_at"], reverse=True)


def get_conversation(store: Any, p: Principal, conversation_id: str) -> dict:
    """返回会话下的 Mission 列表与 Router 线程。"""
    with store.connection() as conn:
        missions = store.research_host.list_missions(
            conn, tenant_id=p.tenant_id, owner_id=p.id, conversation_id=conversation_id
        )
    if not missions:
        raise Denied("会话不存在", "NOT_FOUND", 404)
    return {
        "conversation_id": conversation_id,
        "missions": missions,
        "missions_view": [_mission_view(store, mission) for mission in missions],
    }


def get_mission(store: Any, p: Principal, mission_id: str) -> dict:
    """返回单个 Mission 的完整卡片；越权拒绝。"""
    with store.connection() as conn:
        mission = store.research_host.get_mission(conn, mission_id)
    if mission is None:
        raise Denied("调研任务不存在", "NOT_FOUND", 404)
    if mission["tenant_id"] != p.tenant_id or (mission["owner_id"] != p.id and not p.superuser):
        raise Denied("无权查看该调研任务", "FORBIDDEN", 403)
    return _mission_view(store, mission)


def thread_events(store: Any, p: Principal, thread_id: str, after_id: int = 0) -> list[dict]:
    """读取线程事件并强制校验租户与所属用户权限。"""
    with store.connection() as conn:
        thread = store.research_host.get_thread(conn, thread_id)
        if thread is None:
            raise Denied("线程不存在", "NOT_FOUND", 404)
        if thread["tenant_id"] != p.tenant_id or (thread["user_id"] != p.id and not p.superuser):
            raise Denied("无权读取该线程", "FORBIDDEN", 403)
        return store.research_host.list_events(conn, thread_id, after_id=after_id)


def dispatch_pending_runs(store: Any) -> int:
    """对账 queued Run：补齐缺失的后台 Job（崩溃边界恢复）。"""
    count = 0
    with store.connection() as conn:
        for run in store.research_host.queued_runs(conn):
            if run.get("job_id"):
                continue
            mission = (
                store.research_host.get_mission(conn, run["mission_id"])
                if run["mission_id"]
                else None
            )
            if mission is None:
                store.research_host.transition_run(
                    conn, run["id"], phase=RunPhase.ERROR.value, error="Mission 不存在"
                )
                continue
            p = _load_principal(store, conn, mission["owner_id"])
            job = _enqueue_job(
                conn,
                store,
                p,
                payload={
                    "run_kind": "worker",
                    "run_id": run["id"],
                    "thread_id": run["thread_id"],
                    "mission_id": mission["id"],
                },
                question=mission["original_request"],
                conversation_id=mission["conversation_id"],
                key=f"research-run:{run['id']}",
            )
            store.research_host.transition_run(
                conn, run["id"], phase=RunPhase.SUBMITTED.value, job_id=job["id"]
            )
            count += 1
    return count


def run_thread_id(store: Any, p: Principal, run_id: str) -> str:
    """按 Run 编号解析线程并严格校验租户与所属用户归属，供按 Run 订阅事件使用。"""
    with store.connection() as conn:
        run = store.research_host.get_run(conn, run_id)
        if run is None:
            raise Denied("执行记录不存在", "NOT_FOUND", 404)
        thread = store.research_host.get_thread(conn, run["thread_id"])
        if (
            thread is None
            or thread["tenant_id"] != p.tenant_id
            or (thread["user_id"] != p.id and not p.superuser)
        ):
            raise Denied("无权读取该执行", "FORBIDDEN", 403)
        return run["thread_id"]
