"""任务提交、查询、取消、重试和人工审核。"""

from __future__ import annotations

from typing import Any

from taozhi.domain.access import can_review, can_task
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.roles import is_system_admin


def submit_task(
    store: Any,
    p: Principal,
    *,
    question: str,
    node_id: str,
    conversation_id: str,
    payload_data: dict[str, Any],
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """提交智能问答任务，强制由服务端判定密级上限。"""
    node = node_id or next(
        (m["node_id"] for m in p.memberships if m["role"] in ("leader", "employee")), p.root
    )
    input_level = 3 if p.superuser else (2 if p.leader else 1)
    with store.connection() as c:
        job = store.job_repo.create_job(
            c,
            p,
            "ask",
            node,
            payload_data,
            question,
            input_level,
            idempotency_key,
            conversation_id=conversation_id,
        )
        return {
            "id": job["id"],
            "task_id": job["id"],
            "state": job["state"],
            "message": "任务已提交",
        }


def list_tasks(store: Any, p: Principal, kind: str = "") -> list[dict[str, Any]]:
    """列出当前用户有权限查看的问答与调研任务（批量预检验来源以消除 N+1 查询）。"""
    with store.connection() as c:
        rows = store.job_repo.list_ask_and_research_jobs(c, p.tenant_id, kind=kind)
        permitted = [r for r in rows if can_task(p, r)]
        validity = store.access.batch_sources_validity(c, p, permitted)
        return [
            store.job_repo.present_job(c, p, r, False, valid_override=validity.get(r["id"], False))
            for r in permitted
            if r["owner_id"] == p.id or validity.get(r["id"], False)
        ]


def _attach_feedback_item(
    conn: Any, store: Any, p: Principal, item: dict[str, Any]
) -> dict[str, Any]:
    """在启用反馈仓储时为问答任务展示字典附加当前用户的反馈记录。"""
    ops_repo = getattr(store, "knowledge_ops_repo", None)
    if ops_repo is None or item.get("kind") != "ask":
        return item
    fb_map = ops_repo.get_feedback_map(conn, p.tenant_id, p.id, [item["id"]])
    return {**item, "feedback": fb_map.get(item["id"])}


def get_task(store: Any, p: Principal, task_id: str) -> dict[str, Any]:
    """按编号读取任务详情及完整事件流。"""
    with store.connection() as c:
        r = store.job_repo.get_job(c, p.tenant_id, task_id)
        if not r:
            raise Denied("任务不存在或没有访问权限", "NOT_FOUND", 404)
        return _attach_feedback_item(c, store, p, store.job_repo.present_job(c, p, r))


def get_task_thread(store: Any, p: Principal, task_id: str) -> list[dict[str, Any]]:
    """读取同一会话下按时间正序排列的多轮问答详情，逐轮实时复核访问权限。"""
    with store.connection() as c:
        target = store.job_repo.get_job(c, p.tenant_id, task_id)
        if not target or not can_task(p, target) or target["kind"] != "ask":
            raise Denied("任务不存在或没有访问权限", "NOT_FOUND", 404)
        root_id = str(target.get("conversation_id") or target["id"])
        rows = store.job_repo.list_conversation_ask_jobs(
            c, p.tenant_id, target["owner_id"], root_id
        )
        if not rows:
            rows = [target]
        items: list[dict[str, Any]] = []
        for row in rows:
            if not can_task(p, row):
                continue
            items.append(store.job_repo.present_job(c, p, row))
        ops_repo = getattr(store, "knowledge_ops_repo", None)
        if ops_repo is None or not items:
            return items
        fb_map = ops_repo.get_feedback_map(c, p.tenant_id, p.id, [item["id"] for item in items])
        return [{**item, "feedback": fb_map.get(item["id"])} for item in items]


def submit_task_feedback(
    store: Any,
    p: Principal,
    task_id: str,
    *,
    rating: str,
    reason: str = "",
    comment: str = "",
) -> dict[str, Any]:
    """提交当前用户对已完成知识问答的满意度或未解决反馈。"""
    with store.connection() as c:
        r = store.job_repo.get_job(c, p.tenant_id, task_id)
        if not r or not can_task(p, r):
            raise Denied("任务不存在或没有访问权限", "NOT_FOUND", 404)
        if r["kind"] != "ask":
            raise Denied("仅支持对知识问答任务提交反馈", "INVALID_TASK_KIND", 400)
        if r["owner_id"] != p.id:
            raise Denied("仅提问发起人可对答复提交反馈", "FORBIDDEN", 403)
        if r["state"] != "completed":
            raise Denied("任务尚未完成，暂不能提交反馈", "CONFLICT", 409)
        if r.get("sources") and not store.access.sources_valid(c, p, r["sources"]):
            raise Denied("资料来源已失效，无法提交反馈", "FORBIDDEN", 403)
        saved = store.knowledge_ops_repo.upsert_feedback(
            c,
            tenant_id=p.tenant_id,
            job_id=task_id,
            user_id=p.id,
            rating=rating,
            reason=reason.strip(),
            comment=comment.strip(),
        )
        store.access.audit(
            c,
            p,
            "提交问答反馈",
            task_id,
            r["node_id"],
            r["input_level"],
            detail={"rating": rating, "reason": reason.strip()},
        )
        return saved


def cancel_task(store: Any, p: Principal, task_id: str) -> dict[str, str]:
    """请求取消正在排队、执行或待审核中的任务。"""
    with store.connection() as c:
        r = store.job_repo.get_job(c, p.tenant_id, task_id, for_update=True)
        if not r or not (r["owner_id"] == p.id or p.superuser):
            raise Denied()
        if r["state"] not in ("queued", "running", "review"):
            raise Denied("任务已经结束", "CONFLICT", 409)
        store.job_repo.mark_job_cancelled(c, task_id)
        store.access.audit(c, p, "取消任务", task_id, r["node_id"], r["input_level"])
    return {"message": "已请求取消"}


def retry_task(store: Any, p: Principal, task_id: str) -> dict[str, Any]:
    """递增执行版本号并重新投递任务入队。"""
    with store.connection() as c:
        r = store.job_repo.get_job(c, p.tenant_id, task_id, for_update=True)
        if not r:
            raise Denied("任务不存在或没有访问权限", "NOT_FOUND", 404)
        if not (r["owner_id"] == p.id or p.superuser or is_system_admin(p.role_level)):
            raise Denied("无权操作此任务", "FORBIDDEN", 403)
        if r["state"] == "running":
            raise Denied("任务正在执行中，无需重复发起", "CONFLICT", 409)
        new_ver = (r["run_version"] or 1) + 1
        store.job_repo.requeue_job(c, p.tenant_id, task_id, new_ver)
        store.access.audit(c, p, "重新发起任务", task_id, r["node_id"], r["input_level"])
    return {"message": "任务已重新排队执行", "task_id": task_id, "run_version": new_ver}


def review_task(
    store: Any, p: Principal, task_id: str, *, approve: bool, comment: str
) -> dict[str, str]:
    """审核待人工复核的业务答案并校验双方权限及来源时效。"""
    with store.connection() as c:
        r = store.job_repo.get_job(c, p.tenant_id, task_id, for_update=True)
        if not r:
            raise Denied("任务不存在", "NOT_FOUND", 404)
        if not can_review(p, r) or (r["owner_id"] == p.id and not p.superuser):
            raise Denied("需要对应范围的另一位负责人审核")
        if r["state"] != "review":
            raise Denied("任务不在待审核状态", "CONFLICT", 409)
        if approve:
            owner = store.access.load_principal(c, r["owner_id"])
            if not store.access.sources_valid(c, p, r["sources"]) or not store.access.sources_valid(
                c, owner, r["sources"]
            ):
                raise Denied("来源或权限已变化，请重新查询", "STALE", 409)
            if (r["result"] or {}).get("hard_block"):
                raise Denied("缺少可靠来源，不能审核为事实", "QUALITY_BLOCK", 409)
        store.job_repo.save_task_review(c, p.tenant_id, r["id"], p.id, approve, comment)
        store.access.audit(
            c,
            p,
            "审核业务答案",
            r["id"],
            r["node_id"],
            r["input_level"],
            detail={"decision": "approved" if approve else "rejected"},
        )
    return {"message": "答案已发布" if approve else "答案未通过审核"}
