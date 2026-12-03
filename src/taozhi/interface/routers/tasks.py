"""智能问答、协同调研会话、任务控制流（取消/干预/重试/审核/SSE）与工具路由。"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from taozhi.application.research import conversations
from taozhi.application.services import task_output, task_service, tool_service
from taozhi.domain.interfaces.services import get_services_store
from taozhi.domain.interfaces.research import get_research_store
from taozhi.domain.errors import Denied
from taozhi.interface.schemas.common import Decision
from taozhi.interface.schemas.task import Question, SteerInput, Tool
from taozhi.interface.auth import identity

router = APIRouter(prefix="/api", tags=["tasks"])


@router.post("/tasks", status_code=202)
def ask(
    payload: Question,
    idempotency_key: str | None = Header(default=None, max_length=128),
    p=Depends(identity),
    store=Depends(get_services_store),
):
    """提交智能问答或协同调研任务，内容密级由当前登录主体权限自动确定。"""
    data = payload.model_dump(exclude={"question", "node_id", "input_level", "conversation_id"})
    return task_service.submit_task(store,
        p,
        question=payload.question,
        kind=payload.kind,
        node_id=payload.node_id,
        conversation_id=payload.conversation_id,
        payload_data=data,
        idempotency_key=idempotency_key,
    )


@router.get("/tasks")
def tasks(kind: str = Query(default=""), p=Depends(identity), store=Depends(get_services_store)):
    """列出用户有权查看的问答与协同调研任务摘要。"""
    return {"items": task_service.list_tasks(store, p, kind=kind)}


@router.get("/research/conversations")
def research_conversations(p=Depends(identity), store=Depends(get_services_store)):
    """列出个人协同调研多轮对话会话清单。"""
    return {"items": conversations.list_research_conversations(get_research_store(), p)}


@router.get("/research/conversation/{conversation_id}")
def research_conversation(conversation_id: str, p=Depends(identity), store=Depends(get_services_store)):
    """加载单个协同调研会话的历史轮次、摘要及记忆事实。"""
    return conversations.get_research_conversation(get_research_store(), p, conversation_id)


@router.delete("/research/conversation/{conversation_id}")
def delete_research_conversation(conversation_id: str, p=Depends(identity), store=Depends(get_services_store)):
    """删除个人协同调研会话及关联任务与事件流水。"""
    return conversations.delete_research_conversation(get_research_store(), p, conversation_id)


@router.get("/tasks/{task_id}/research-tasks")
def research_tasks(task_id: str, p=Depends(identity), store=Depends(get_services_store)):
    """读取调研任务板的任务、结果与评论。"""
    return task_service.list_research_tasks(store, p, task_id)


@router.get("/tasks/{task_id}")
def task(task_id: str, p=Depends(identity), store=Depends(get_services_store)):
    """获取单个任务详情与完整阶段事件。"""
    return task_service.get_task(store, p, task_id)


@router.post("/tasks/{task_id}/cancel")
def cancel(task_id: str, p=Depends(identity), store=Depends(get_services_store)):
    """请求取消排队、执行或待审核中的任务。"""
    return task_service.cancel_task(store, p, task_id)


@router.post("/tasks/{task_id}/steer")
def steer(task_id: str, payload: SteerInput, p=Depends(identity), store=Depends(get_services_store)):
    """向进行中的协同调研任务下发幂等动态干预指令。"""
    return conversations.steer_task(get_research_store(), p, task_id, text=payload.input, request_id=payload.request_id)


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: str, p=Depends(identity), store=Depends(get_services_store)):
    """递增执行版本并重新入队重试失败或已取消任务。"""
    return task_service.retry_task(store, p, task_id)


@router.post("/tasks/{task_id}/review")
def review(task_id: str, payload: Decision, p=Depends(identity), store=Depends(get_services_store)):
    """人工审核待确认的业务答案。"""
    return task_service.review_task(store, p, task_id, approve=payload.approve, comment=payload.comment)


@router.get("/tasks/{task_id}/events")
async def events(
    task_id: str, request: Request, after: int = Query(0, ge=0, le=2**63 - 1),
    last_event_id: int | None = Header(None, alias="Last-Event-ID", ge=0, le=2**63 - 1), p=Depends(identity),
    store=Depends(get_services_store),
):
    """按稳定游标实时投递阶段和正文，支持浏览器重连后续读及终态回源。"""
    start = max(after, last_event_id or 0)
    initial = await asyncio.to_thread(task_output.read_stream_page, store, p, task_id, start, draft_visible=start > 0)

    def frame(event: str, data: dict) -> str:
        """把事件记录编码为 SSE 帧。

        Args:
            event: 事件名；stage 为默认事件。
            data: 事件数据，含可选整数 id。

        Returns:
            可直接写入响应流的 SSE 文本帧。
        """
        event_id = f"id: {data['id']}\n" if isinstance(data.get("id"), int) else ""
        name = "" if event == "stage" else f"event: {event}\n"
        return f"{event_id}{name}data: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def stream():
        """持续读取并推送任务事件，处理断线重连、草稿撤回与终态回执。"""
        page = initial
        displayed = start > 0
        resuming = last_event_id is not None and start > 0
        previous_version = page.run_version
        checked_at = time.monotonic()
        while True:
            if await request.is_disconnected():
                return
            if displayed and (previous_version != page.run_version or not page.output_allowed):
                yield frame("result_reset", {"run_version": page.run_version})
                displayed = False
            previous_version = page.run_version
            for event, record in page.events:
                if event == "result_delta":
                    displayed = True
                elif event == "result_reset":
                    displayed = False
                yield frame(event, record)
            if page.terminal is not None:
                yield frame("done", page.terminal)
                return
            if not page.has_more:
                if resuming:
                    if page.output_allowed:
                        yield frame("result_resume", {"run_version": page.run_version})
                    resuming = False
                yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)
            try:
                current = await asyncio.to_thread(identity, request)
                check_idle = time.monotonic() - checked_at >= 5
                page = await asyncio.to_thread(task_output.read_stream_page, store, current, task_id, page.cursor,
                                               draft_visible=displayed, check_idle=check_idle)
                if check_idle or page.events:
                    checked_at = time.monotonic()
            except Denied:
                yield frame("result_reset", {"run_version": previous_version})
                yield frame("done", {"id": task_id, "run_version": previous_version})
                return

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/tools")
def tool(payload: Tool, p=Depends(identity), store=Depends(get_services_store)):
    """前端直接调用的受控业务查询或文档检索工具端点。"""
    return tool_service.execute_tool(store, p, name=payload.name, query=payload.query, identifier=payload.identifier)
