"""系统健康检查、工作台概览、经营看板、审计与知识图谱路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from taozhi.application.bi.dashboard import get_bi_dashboard, get_dashboard_summary
from taozhi.application.documents.service import list_knowledge_map
from taozhi.domain.interfaces.services import get_services_store
from taozhi.domain.interfaces.document_store import get_document_store
from taozhi.domain.interfaces.bi import get_bi_store
from taozhi.application.services import admin_service
from taozhi.interface.auth import identity

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
def health(store=Depends(get_services_store)):
    """数据库连通性与工作节点运行健康探针。"""
    return admin_service.get_health_status(store)


@router.get("/info")
def info(store=Depends(get_services_store)):
    """读取租户工作台基础配置与快捷登录视图。"""
    return admin_service.get_portal_info(store)


@router.get("/system/status")
def system_status(p=Depends(identity), store=Depends(get_services_store)):
    """管理员查询模型、业务中台与向量检索就绪度。"""
    return admin_service.get_system_status(store, p)


@router.get("/audit")
def audit_list(p=Depends(identity), store=Depends(get_services_store)):
    """按组织范围与角色密级过滤安全审计流水。"""
    return {"items": admin_service.list_audit_events_for_principal(store, p)}


@router.get("/dashboard")
def dashboard(p=Depends(identity), document_store=Depends(get_document_store), bi_store=Depends(get_bi_store)):
    """返回工作台首页聚合统计。"""
    return get_dashboard_summary(bi_store, document_store, p)


@router.get("/bi/dashboard")
def bi_dashboard(days: int = Query(30, ge=7, le=365), p=Depends(identity), bi_store=Depends(get_bi_store)):
    """数据中台经营看板：全部指标源自语义层受控执行。"""
    return get_bi_dashboard(bi_store, p, days)


@router.get("/knowledge-map")
def knowledge_map(p=Depends(identity), document_store=Depends(get_document_store)):
    """查询用户可见的已发布文档实体关系图谱。"""
    return {"items": list_knowledge_map(document_store, p)}
