"""企业知识缺口汇总、处理流转与回归评测草案接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from taozhi.application.services import knowledge_ops_service
from taozhi.domain.interfaces.ports import get_services_store
from taozhi.interface.auth import identity
from taozhi.interface.schemas.task import KnowledgeGapUpdateInput

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


@router.get("/gaps")
def list_gaps(
    status: str = Query(default="", pattern=r"^(|open|in_progress|resolved|ignored)$"),
    limit: int = Query(default=100, ge=1, le=500),
    p=Depends(identity),
    store=Depends(get_services_store),
):
    """按问题指纹聚合并列出权限范围内的知识库缺口与低满意度问答。"""
    return {
        "items": knowledge_ops_service.list_knowledge_gaps(
            store, p, status_filter=status, limit=limit
        )
    }


@router.patch("/gaps/{fingerprint}")
def update_gap(
    fingerprint: str,
    payload: KnowledgeGapUpdateInput,
    p=Depends(identity),
    store=Depends(get_services_store),
):
    """更新指定问题指纹的知识缺口治理状态并关联补充文档。"""
    return knowledge_ops_service.update_knowledge_gap(
        store,
        p,
        fingerprint,
        status=payload.status,
        linked_document_id=payload.linked_document_id,
        note=payload.note,
    )


@router.get("/gaps/{fingerprint}/eval-draft")
def gap_eval_draft(
    fingerprint: str,
    p=Depends(identity),
    store=Depends(get_services_store),
):
    """将指定线上知识缺口导出为可纳入离线评测的用例草案。"""
    return knowledge_ops_service.build_gap_eval_draft(store, p, fingerprint)
