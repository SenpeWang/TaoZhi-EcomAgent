"""系统健康检查、工作台概览、经营看板、审计与知识图谱路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from taozhi.application.bi.dashboard import get_dashboard_summary
from taozhi.application.documents.service import list_knowledge_map
from taozhi.application.services import admin_service
from taozhi.domain.interfaces.ports import get_bi_store, get_document_store, get_services_store
from taozhi.interface.auth import identity

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/live")
def live():
    """进程级存活探针，不访问外部依赖。"""
    return {"status": "ok"}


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
def dashboard(
    p=Depends(identity), document_store=Depends(get_document_store), bi_store=Depends(get_bi_store)
):
    """返回工作台首页聚合统计。"""
    return get_dashboard_summary(bi_store, document_store, p)


@router.get("/knowledge-map")
def knowledge_map(p=Depends(identity), document_store=Depends(get_document_store)):
    """查询用户可见的已发布文档实体关系图谱。"""
    return {"items": list_knowledge_map(document_store, p)}
