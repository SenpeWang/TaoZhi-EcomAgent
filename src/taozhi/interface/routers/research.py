"""调研 Host HTTP 路由：会话消息、Mission 卡、停止与事件流。"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from taozhi.application.research.host import service
from taozhi.config import load_config
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.ports import get_research_store
from taozhi.interface.auth import identity
from taozhi.interface.schemas.research import ResearchConversationInput, ResearchMessageInput

router = APIRouter(prefix="/api/research", tags=["research"])


@router.post("/conversations", status_code=201)
def create_conversation(
    payload: ResearchConversationInput, p=Depends(identity), store=Depends(get_research_store)
):
    """创建逻辑会话（真实落库在首条消息到达时完成）。"""
    return {"conversation_id": store.research_host.new_id("conv"), "title": payload.title}


@router.get("/conversations")
def conversations(p=Depends(identity), store=Depends(get_research_store)):
    """列出当前用户的调研会话。"""
    return {"items": service.list_conversations(store, p)}


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, p=Depends(identity), store=Depends(get_research_store)):
    """读取会话下的 Mission 与 Worker 视图。"""
    return service.get_conversation(store, p, conversation_id)


@router.post("/conversations/{conversation_id}/messages", status_code=202)
def post_message(
    conversation_id: str,
    payload: ResearchMessageInput,
    idempotency_key: str | None = Header(default=None, max_length=128),
    p=Depends(identity),
    store=Depends(get_research_store),
):
    """提交用户新问题/追问/停止指令，交由 Router 派工。"""
    return service.submit_user_message(
        store,
        p,
        conversation_id=conversation_id,
        content=payload.input,
        request_id=(idempotency_key or payload.request_id or ""),
    )


@router.get("/missions/{mission_id}")
def mission(mission_id: str, p=Depends(identity), store=Depends(get_research_store)):
    """读取 Mission 卡：Run、消息、交付、检查、验收与账本。"""
    return service.get_mission(store, p, mission_id)


@router.post("/missions/{mission_id}/messages", status_code=202)
def post_mission_message(
    mission_id: str,
    payload: ResearchMessageInput,
    idempotency_key: str | None = Header(default=None, max_length=128),
    p=Depends(identity),
    store=Depends(get_research_store),
):
    """向 Mission 所属会话追加消息（仍由 Router 决定去向）。"""
    view = service.get_mission(store, p, mission_id)
    conversation_id = view["mission"]["conversation_id"]
    return service.submit_user_message(
        store,
        p,
        conversation_id=conversation_id,
        content=payload.input,
        request_id=(idempotency_key or payload.request_id or ""),
    )


@router.post("/missions/{mission_id}/stop")
def stop(mission_id: str, p=Depends(identity), store=Depends(get_research_store)):
    """停止 Mission（终态）并取消执行。"""
    return service.stop_mission(store, p, mission_id)


_TERMINAL_RUN_PHASES = frozenset({"succeeded", "error", "timeout", "cancelled", "interrupted"})


@router.get("/threads/{thread_id}/events")
async def thread_events(
    thread_id: str,
    request: Request,
    after: int = Query(0, ge=0, le=2**63 - 1),
    last_event_id: int | None = Header(None, alias="Last-Event-ID", ge=0, le=2**63 - 1),
    p=Depends(identity),
    store=Depends(get_research_store),
):
    """按游标持续投递线程事件，支持 15s 心跳、周期复核会话权限与终态自动关闭。"""
    start = max(after, last_event_id or 0)
    await asyncio.to_thread(service.thread_events, store, p, thread_id, start)
    try:
        ttl = float(load_config().task_timeout)
    except Exception:
        ttl = 600.0

    async def generator():
        """轮询线程事件并以 SSE 帧输出，客户端断开、会话失效或 Run 终态后结束。"""
        cursor = start
        current_principal = p
        checked_at = time.monotonic()
        deadline = time.monotonic() + ttl
        last_heartbeat = time.monotonic()
        poll_sleep = 0.1
        while time.monotonic() < deadline and not await request.is_disconnected():
            now = time.monotonic()
            if now - checked_at >= 5.0:
                try:
                    current_principal = await asyncio.to_thread(identity, request)
                except Denied:
                    return
                checked_at = now
            rows = await asyncio.to_thread(
                service.thread_events, store, current_principal, thread_id, cursor
            )
            terminal_reached = False
            for row in rows:
                cursor = max(cursor, int(row["id"]))
                payload = dict(row["payload"] or {})
                payload.setdefault("event_id", row["id"])
                yield (
                    f"event: {row['event_type']}\n"
                    f"id: {row['id']}\n"
                    f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                )
                if (
                    row["event_type"] == "run_state"
                    and str(payload.get("phase") or "") in _TERMINAL_RUN_PHASES
                ):
                    terminal_reached = True
            if terminal_reached:
                return
            if rows:
                poll_sleep = 0.1
                last_heartbeat = time.monotonic()
            else:
                if now - last_heartbeat >= 15.0:
                    yield ": heartbeat\n\n"
                    last_heartbeat = now
                await asyncio.sleep(poll_sleep)
                poll_sleep = min(0.5, poll_sleep * 1.5)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: str,
    request: Request,
    after: int = Query(0, ge=0, le=2**63 - 1),
    last_event_id: int | None = Header(None, alias="Last-Event-ID", ge=0, le=2**63 - 1),
    p=Depends(identity),
    store=Depends(get_research_store),
):
    """按 Run 定位线程后持续投递事件，兼容前端按 Run 订阅。"""
    thread_id = await asyncio.to_thread(service.run_thread_id, store, p, run_id)
    return await thread_events(
        thread_id, request, after=after, last_event_id=last_event_id, p=p, store=store
    )
