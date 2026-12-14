"""数据中心经营看板与独立指标智能问数 HTTP 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query

from taozhi.application.bi import service as bi_service
from taozhi.application.bi.dashboard import get_bi_dashboard
from taozhi.domain.interfaces.ports import get_bi_store, get_services_store
from taozhi.interface.auth import identity
from taozhi.interface.schemas.bi import BiQueryInput

router = APIRouter(prefix="/api/bi", tags=["bi"])


@router.get("/dashboard")
def bi_dashboard(
    days: int = Query(30, ge=7, le=365), p=Depends(identity), bi_store=Depends(get_bi_store)
):
    """数据中台经营看板：全部指标源自语义层受控执行。"""
    return get_bi_dashboard(bi_store, p, days)


@router.post("/queries", status_code=202)
def create_bi_query(
    payload: BiQueryInput,
    idempotency_key: str | None = Header(default=None, max_length=128),
    p=Depends(identity),
    store=Depends(get_services_store),
):
    """提交指标智能问数异步任务，与知识问答入口物理隔离。"""
    return bi_service.submit_bi_query(
        store,
        p,
        question=payload.question,
        node_id=payload.node_id,
        require_review=payload.require_review,
        idempotency_key=idempotency_key,
    )


@router.get("/queries")
def list_bi_queries(p=Depends(identity), store=Depends(get_services_store)):
    """列出当前用户有权查看的指标智能问数任务列表。"""
    return {"items": bi_service.list_bi_queries(store, p)}
