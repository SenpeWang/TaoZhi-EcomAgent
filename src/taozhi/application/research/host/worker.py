"""Worker Run 执行：消费收件箱、调用现有 research graph、写交付/检查/验收/账本。"""
from __future__ import annotations

import hashlib
from typing import Any

from taozhi.application.research.graph import execute_autonomous_agents
from taozhi.application.research.task_board import TaskBoard, use_task_board
from taozhi.config import get_settings
from taozhi.domain.research_host import (
    AcceptanceOutcome,
    DeliveryStatus,
    MissionPolicy,
    MissionStatus,
    RunPhase,
    delivery_revision,
)

from .checks import run_independent_acceptance, run_self_checks


def _claim_steering(store: Any, thread_id: str, run_id: str, limit: int = 20) -> list[str]:
    """原子认领线程待消费消息并返回其正文，供模型上下文注入。"""
    with store.connection() as conn:
        rows = store.research_host.claim_inbox(conn, thread_id=thread_id, run_id=run_id, limit=limit)
        messages = []
        for row in rows:
            message = store.research_host.get_message(conn, row["message_id"])
            if message is not None:
                messages.append(str(message["content"]))
        return messages


def _emit(store: Any, *, tenant_id: str, thread_id: str, run_id: str,
          event_type: str, payload: dict) -> None:
    """把一条 Research 事件写入线程事件流。"""
    with store.connection() as conn:
        store.research_host.append_event(conn, tenant_id=tenant_id, thread_id=thread_id,
                                         run_id=run_id, event_type=event_type, payload=payload)


def _record_ledger(store: Any, mission_id: str, run_id: str, result: dict) -> list[dict]:
    """把工具调用与证据池写入操作/证据账本，并返回证据投影。"""
    evidence_rows: list[dict] = []
    with store.connection() as conn:
        for agent in result.get("subagents") or []:
            if not isinstance(agent, dict):
                continue
            for tool in agent.get("tools") or []:
                if not isinstance(tool, dict):
                    continue
                operation_id = store.research_host.new_id("op")
                store.research_host.insert_operation(
                    conn,
                    id=operation_id,
                    mission_id=mission_id,
                    run_id=run_id,
                    tool_name=str(tool.get("name") or ""),
                    request_sha256=hashlib.sha256(
                        str(tool.get("parameters") or {}).encode("utf-8")).hexdigest(),
                    arguments=tool.get("parameters") or {},
                    outcome=str(tool.get("status") or ""),
                    data_count=tool.get("data_count") or 0,
                    result_ref=str(tool.get("result_summary") or "")[:500],
                )
        for item in result.get("evidence_pool") or []:
            if not isinstance(item, dict):
                continue
            evidence_rows.append(item)
            store.research_host.upsert_evidence(
                conn,
                evidence_id=str(item.get("evidence_id") or store.research_host.new_id("ev")),
                mission_id=mission_id,
                run_id=run_id,
                channel=str(item.get("channel") or ""),
                status=str(item.get("status") or ""),
                summary=str(item.get("summary") or ""),
                key_metrics=item.get("key_metrics") or [],
                gaps=item.get("gaps_or_errors") or [],
            )
    return evidence_rows


def _finish_mission(store: Any, mission: dict, *, delivery_id: str, run_id: str,
                    thread_id: str, policy: MissionPolicy) -> bool:
    """按交付/检查/验收条件判定并落 Mission completed；返回是否完成。"""
    with store.connection() as conn:
        checks = store.research_host.list_checks(conn, mission["id"], run_id=run_id)
        delivery = store.research_host.get_delivery(conn, delivery_id)
        acceptance = store.research_host.latest_acceptance(conn, delivery_id)
        from taozhi.domain.research_host import Check, CheckOutcome, Delivery

        check_objects = [
            Check(id=row["id"], mission_id=row["mission_id"], run_id=row["run_id"] or "",
                  check_type=row["check_type"], outcome=CheckOutcome(row["outcome"]),
                  subject=row["subject"] or "", coverage=row["coverage"] or {},
                  evidence=tuple(row["evidence"] or []))
            for row in checks
        ]
        delivery_obj = Delivery(
            id=delivery["id"], mission_id=delivery["mission_id"], run_id=delivery["run_id"],
            revision=delivery["revision"], status=DeliveryStatus(delivery["status"]),
            summary=delivery["summary"], report_text=delivery["report_text"],
            self_check=tuple(delivery["self_check"] or []),
            question_id=delivery["question_id"])
        from taozhi.domain.research_host import Acceptance, mission_delivered

        acceptance_obj = None
        if acceptance is not None:
            acceptance_obj = Acceptance(
                id=acceptance["id"], mission_id=acceptance["mission_id"],
                delivery_id=acceptance["delivery_id"],
                delivery_revision=acceptance["delivery_revision"],
                outcome=AcceptanceOutcome(acceptance["outcome"]),
                checks=tuple(acceptance["checks"] or []),
                evidence=tuple(acceptance["evidence"] or []))
        if mission_delivered(policy=policy, delivery=delivery_obj, checks=check_objects,
                             acceptance=acceptance_obj):
            store.research_host.update_mission(conn, mission["id"], status=MissionStatus.COMPLETED.value)
            store.research_host.append_event(
                conn, tenant_id=mission["tenant_id"], thread_id=thread_id,
                run_id=delivery["run_id"], event_type="mission_state",
                payload={"mission_id": mission["id"],
                         "status": MissionStatus.COMPLETED.value})
            return True
    return False


def run_worker_run(store: Any, job: dict, payload: dict) -> None:
    """执行一次 Worker Run 并交付结果；异常时写失败终态但不伪造交付。"""
    run_id = str(payload["run_id"])
    thread_id = str(payload["thread_id"])
    mission_id = str(payload.get("mission_id") or "")
    settings = get_settings()
    with store.connection() as conn:
        run = store.research_host.get_run(conn, run_id, for_update=True)
        if run is None or run["phase"] not in ("queued", "submitted"):
            try:
                store.job_repo.mark_job_failed_or_cancelled(
                    conn, job, "failed", "调研 Run 已结束或不可执行，拒绝重复执行")
            except Exception:
                pass
            return
        mission = (store.research_host.get_mission(conn, mission_id, for_update=True)
                   if mission_id else None)
        if mission is None:
            store.research_host.transition_run(conn, run_id, phase=RunPhase.ERROR.value,
                                               error="Mission 不存在", job_id=job["id"])
            return
        if mission["status"] == MissionStatus.STOPPED.value:
            store.research_host.transition_run(conn, run_id, phase=RunPhase.CANCELLED.value,
                                               job_id=job["id"])
            return
        store.research_host.transition_run(conn, run_id, phase=RunPhase.RUNNING.value,
                                           job_id=job["id"])
        policy = MissionPolicy.from_dict(mission["policy"])
        authorization = mission["authorization_refs"] or {}
        confirmed = bool(authorization.get("confirmed"))
        previous_delivery = store.research_host.latest_delivery(conn, mission_id)
        if previous_delivery is not None and previous_delivery["status"] == DeliveryStatus.BLOCKED.value:
            authorization = {**authorization, "confirmed": True}
            confirmed = True
        claimed = store.research_host.claim_inbox(conn, thread_id=thread_id, run_id=run_id)
        steering = []
        for row in claimed:
            message = store.research_host.get_message(conn, row["message_id"])
            if message is not None:
                steering.append(str(message["content"]))
                if str(message.get("purpose")) == "question_answer":
                    authorization = {**authorization, "confirmed": True}
                    confirmed = True
        store.research_host.update_mission(
            conn, mission_id, mandate_scope=None,
        )

    def emit_event(stage: str, progress: int) -> None:
        """把 Worker 阶段事件写入线程事件流并更新 Job 阶段。"""
        with store.connection() as conn:
            store.research_host.append_event(
                conn, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
                event_type="stage", payload={"stage": stage, "progress": int(progress)})
            try:
                store.job_repo.update_job_stage(conn, job["tenant_id"], job["id"],
                                                job["run_version"], stage, int(progress))
            except Exception:
                pass

    def delta(text: str | None) -> None:
        """把报告正文增量写入事件流；空值表示撤回上一份草稿。"""
        _emit(store, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
              event_type="result_delta", payload={"text": text or ""})

    def working_memory(payload: dict) -> None:
        """把工作记忆快照写入线程事件流，供前端渲染任务步骤树。"""
        _emit(store, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
              event_type="working_memory", payload=payload)

    def model_call(role: str, event: dict) -> None:
        """把一次调研模型调用写入账本，供轨迹与用量核对。"""
        with store.connection() as conn:
            store.research_host.record_model_call(conn, job, role, event)

    def check_cancel() -> bool:
        """检查 Mission 是否停止或 Run 是否已取消。"""
        with store.connection() as conn:
            current = store.research_host.get_run(conn, run_id)
            row = store.research_host.get_mission(conn, mission_id)
            return (current is None or current["phase"] == RunPhase.CANCELLED.value
                    or row is None or row["status"] == MissionStatus.STOPPED.value)

    def fetch_steering() -> list[str]:
        """在运行中继续认领新到消息，作为动态干预返回。"""
        return _claim_steering(store, thread_id, run_id)

    board = TaskBoard(store=store, tenant_id=mission["tenant_id"], job_id=job["id"],
                      run_version=job["run_version"])
    try:
        with use_task_board(board), store.checkpointer() as saver:
            result = execute_autonomous_agents(
                keyword=mission["title"] or mission["original_request"],
                user_query=mission["original_request"],
                job_id=thread_id,
                tenant_id=mission["tenant_id"],
                run_version=1,
                conversation_id=mission["conversation_id"],
                memory_recall=bool(settings.memory_recall_enabled),
                checkpointer=saver,
                require_checkpointer=True,
                emit_event_fn=emit_event,
                result_delta_fn=delta,
                result_reset_fn=lambda: delta(None),
                model_call_fn=model_call,
                working_memory_fn=working_memory,
                initial_steering=steering,
                timeout_seconds=max(240.0, float(settings.llm_timeout or 90.0) * 2.5),
                max_turns=int(settings.research_max_turns),
                max_parallel_subagents=int(settings.research_max_parallel_subagents),
                max_subagent_steps=int(settings.research_max_subagent_steps),
                check_cancel_fn=check_cancel,
                fetch_steering_fn=fetch_steering,
            )
    except Exception as exc:
        with store.connection() as conn:
            store.research_host.transition_run(conn, run_id, phase=RunPhase.ERROR.value,
                                               error=str(exc)[:500])
            store.research_host.append_event(
                conn, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
                event_type="run_state",
                payload={"run_id": run_id, "phase": RunPhase.ERROR.value})
            try:
                store.job_repo.mark_job_failed_or_cancelled(
                    conn, job, "cancelled" if check_cancel() else "failed",
                    "调研执行失败，请重试或联系管理员")
            except Exception:
                pass
        raise

    with store.connection() as conn:
        store.research_host.set_run_result(conn, run_id, result)
    report = str(result.get("report") or "")
    evidence_rows = _record_ledger(store, mission_id, run_id, result)
    checks = run_self_checks(report, result, evidence_rows)
    report_sha = hashlib.sha256(report.encode("utf-8")).hexdigest()
    revision = delivery_revision(run_id, report_sha)
    delivery_id = store.research_host.new_id("delivery")
    ready = bool(report)
    status = DeliveryStatus.READY.value if ready else DeliveryStatus.FAILED.value
    question_id = None
    if policy.require_confirmation and ready and not confirmed:
        status = DeliveryStatus.BLOCKED.value
        question_id = store.research_host.new_id("question")
    with store.connection() as conn:
        store.research_host.mark_inbox_injected(conn, run_id=run_id)
        store.research_host.insert_delivery(
            conn,
            id=delivery_id,
            mission_id=mission_id,
            run_id=run_id,
            revision=revision,
            status=status,
            summary=report[:4000],
            report_text=report,
            report_sha256=report_sha,
            self_check=[{"check": c.check_type, "outcome": c.outcome.value} for c in checks],
            question_id=question_id,
        )
        for check in checks:
            store.research_host.insert_check(
                conn, id=store.research_host.new_id("check"), mission_id=mission_id, run_id=run_id,
                check_type=check.check_type, subject=check.subject,
                outcome=check.outcome.value, coverage=check.coverage,
                evidence=list(check.evidence), measurement_version="")
        if question_id:
            store.research_host.append_event(
                conn, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
                event_type="delivery",
                payload={"mission_id": mission_id, "delivery_id": delivery_id,
                         "status": status, "question_id": question_id,
                         "question": "报告已生成，请确认是否交付。"})
        elif status == DeliveryStatus.READY.value:
            store.research_host.append_event(
                conn, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
                event_type="delivery",
                payload={"mission_id": mission_id, "delivery_id": delivery_id,
                         "status": status})

    if status == DeliveryStatus.READY.value:
        if policy.independent_acceptance:
            outcome, reason, findings = run_independent_acceptance(report, evidence_rows, checks)
            with store.connection() as conn:
                store.research_host.insert_acceptance(
                    conn, id=store.research_host.new_id("accept"), mission_id=mission_id,
                    delivery_id=delivery_id, delivery_revision=revision,
                    outcome=outcome.value,
                    checks=[{"reason": reason, "findings": findings}], evidence=[])
                store.research_host.append_event(
                    conn, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
                    event_type="acceptance",
                    payload={"mission_id": mission_id, "delivery_id": delivery_id,
                             "outcome": outcome.value})
        _finish_mission(store, mission, delivery_id=delivery_id, run_id=run_id,
                        thread_id=thread_id, policy=policy)

    phase = (RunPhase.INTERRUPTED.value if question_id else RunPhase.SUCCEEDED.value)
    with store.connection() as conn:
        store.research_host.transition_run(conn, run_id, phase=phase)
        store.research_host.append_event(
            conn, tenant_id=mission["tenant_id"], thread_id=thread_id, run_id=run_id,
            event_type="run_state", payload={"run_id": run_id, "phase": phase})
        try:
            store.job_repo.complete_job(
                conn, tenant_id=job["tenant_id"], job_id=job["id"], run_version=job["run_version"],
                state="completed", stage="调研报告已生成" if ready else "调研未产出报告",
                result={"report": report, "mission_id": mission_id, "delivery_id": delivery_id})
        except Exception:
            pass