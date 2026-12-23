"""跨入口统一网关 HTTP 路由：单次解析并派发到 RAG / BI / Research。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header

from taozhi.application.services import entry_service
from taozhi.domain.interfaces.ports import (
    get_bi_store,
    get_research_store,
    get_services_store,
)
from taozhi.interface.auth import identity
from taozhi.interface.schemas.entry import EntryMessageInput

router = APIRouter(prefix="/api/entry", tags=["entry"])


@router.post("/messages", status_code=202)
def post_entry_message(
    payload: EntryMessageInput,
    idempotency_key: str | None = Header(default=None, max_length=128),
    p=Depends(identity),
    services_store=Depends(get_services_store),
    bi_store=Depends(get_bi_store),
    research_store=Depends(get_research_store),
):
    """通过统一 EntryGateway 完成指代改写、过滤条件提取与路由派发。"""
    return entry_service.submit_entry_message(
        services_store=services_store,
        bi_store=bi_store,
        research_store=research_store,
        p=p,
        content=payload.input,
        conversation_id=payload.conversation_id,
        node_id=payload.node_id,
        channel=payload.channel,
        allow_external=payload.allow_external,
        require_review=payload.require_review,
        request_id=(idempotency_key or payload.request_id or ""),
    )
