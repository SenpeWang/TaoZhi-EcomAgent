"""跨入口统一网关分发服务：单次解析并路由至 RAG / BI / Research 或直接澄清拒绝。"""

from __future__ import annotations

from typing import Any, Literal

from taozhi.application.bi import service as bi_service
from taozhi.application.orchestration.entry_gateway import EntryRequest, resolve_entry
from taozhi.application.research.host import service as research_host_service
from taozhi.application.services import task_service
from taozhi.domain.entities import Principal
from taozhi.domain.entry_gateway import (
    ALL_ENTRY_ROUTES,
    BI_ROUTES,
    RAG_ROUTES,
    RESEARCH_ROUTES,
    EntryRoute,
)
from taozhi.domain.errors import Denied

EntryChannel = Literal["auto", "rag", "bi", "research"]

_CHANNEL_ROUTES: dict[EntryChannel, tuple[frozenset[EntryRoute], EntryRoute]] = {
    "auto": (ALL_ENTRY_ROUTES, "rag"),
    "rag": (RAG_ROUTES, "rag"),
    "bi": (BI_ROUTES, "bi"),
    "research": (RESEARCH_ROUTES, "deep_research"),
}


def _load_active_missions(
    research_store: Any, p: Principal, conversation_id: str
) -> tuple[dict[str, Any], ...]:
    """加载当前用户指定会话下的调研 Mission 摘要列表。"""
    if not conversation_id or research_store is None:
        return ()
    with research_store.connection() as conn:
        rows = research_store.research_host.list_missions(
            conn,
            tenant_id=p.tenant_id,
            owner_id=p.id,
            conversation_id=conversation_id,
        )
    return tuple(rows or ())


def submit_entry_message(
    *,
    services_store: Any,
    bi_store: Any,
    research_store: Any,
    p: Principal,
    content: str,
    conversation_id: str = "",
    node_id: str = "",
    channel: EntryChannel = "auto",
    allow_external: bool = True,
    require_review: bool = False,
    request_id: str = "",
) -> dict[str, Any]:
    """执行统一入口网关解析，并按最终路由将请求无损派发至唯一目标引擎。"""
    text = content.strip()
    if not text:
        raise Denied("请输入问题或指令", "INVALID_INPUT", 422)

    allowed_routes, default_route = _CHANNEL_ROUTES[channel]
    input_level = 3 if p.superuser else (2 if p.leader else 1)
    allow_external_llm = bool(allow_external and input_level < 3)
    missions = (
        _load_active_missions(research_store, p, conversation_id)
        if allowed_routes & RESEARCH_ROUTES
        else ()
    )

    plan = resolve_entry(
        EntryRequest(
            raw_query=text,
            allowed_routes=allowed_routes,
            default_route=default_route,
            active_missions=missions,
            allow_external_llm=allow_external_llm,
        )
    )
    plan_dict = plan.to_dict()

    if plan.mode == "refused":
        return {
            "status": "refused",
            "route": plan.route,
            "standalone_query": plan.standalone_query,
            "message": plan.refusal_message,
            "plan": plan_dict,
        }
    if plan.route == "clarify":
        return {
            "status": "clarify",
            "route": "clarify",
            "standalone_query": plan.standalone_query,
            "question": plan.clarification_question or "请补充具体的对象、范围或目标后再试。",
            "plan": plan_dict,
        }
    if plan.route == "ignore":
        return {
            "status": "ignored",
            "route": "ignore",
            "standalone_query": plan.standalone_query,
            "message": "已收到。",
            "plan": plan_dict,
        }

    if plan.route == "rag":
        dispatched = task_service.submit_task(
            services_store,
            p,
            question=text,
            node_id=node_id,
            conversation_id=conversation_id,
            payload_data={
                "allow_external": allow_external,
                "require_review": require_review,
                "entry_plan": plan_dict,
            },
            idempotency_key=request_id or None,
        )
        return {
            "status": "dispatched",
            "target_kind": "rag",
            "route": plan.route,
            "standalone_query": plan.standalone_query,
            "dispatch": dispatched,
            "plan": plan_dict,
        }

    if plan.route == "bi":
        dispatched = bi_service.submit_bi_query(
            bi_store,
            p,
            question=text,
            node_id=node_id,
            require_review=require_review,
            idempotency_key=request_id or None,
            entry_plan=plan_dict,
        )
        return {
            "status": "dispatched",
            "target_kind": "bi",
            "route": plan.route,
            "standalone_query": plan.standalone_query,
            "dispatch": dispatched,
            "plan": plan_dict,
        }

    dispatched = research_host_service.submit_user_message(
        research_store,
        p,
        conversation_id=conversation_id,
        content=text,
        request_id=request_id,
        entry_plan=plan_dict,
    )
    return {
        "status": "dispatched",
        "target_kind": "research",
        "route": plan.route,
        "standalone_query": plan.standalone_query,
        "dispatch": dispatched,
        "plan": plan_dict,
    }
