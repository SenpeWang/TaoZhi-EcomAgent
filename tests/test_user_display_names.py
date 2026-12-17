"""校验全站各角色与业务实体的人员显示名解析（审批、审计、知识缺口与仓储 SQL）。"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace

from taozhi.application.services import admin_service, knowledge_ops_service
from taozhi.domain.entities import Principal


def _make_principal(user_id: str, username: str, display_name: str, role_level: int) -> Principal:
    """构造测试用主体实体。"""
    nodes = {
        "org_root": {
            "id": "org_root",
            "name": "示例电商集团",
            "kind": "company",
            "parent_id": None,
        },
        "org_ops": {
            "id": "org_ops",
            "name": "电商运营部",
            "kind": "department",
            "parent_id": "org_root",
        },
    }
    memberships = (
        [{"node_id": "org_root", "role": "boss"}]
        if role_level == 3
        else [{"node_id": "org_ops", "role": "leader"}]
        if role_level == 2
        else [{"node_id": "org_ops", "role": "employee"}]
        if role_level == 1
        else []
    )
    return Principal(
        user_id,
        "tenant_1",
        username,
        display_name,
        role_level,
        1,
        False,
        memberships,
        nodes,
    )


def test_list_approvals_resolves_names_for_all_roles_and_kinds():
    """验证所有审批类型与各角色均返回申请人名称、对象标题及可读载荷字段。"""
    users = [
        {"id": "user_owner", "username": "owner", "display_name": "公司老板"},
        {"id": "user_admin", "username": "admin", "display_name": "系统管理员"},
        {"id": "user_leader", "username": "leader", "display_name": "运营组长"},
        {"id": "user_staff", "username": "staff", "display_name": "运营员工"},
    ]
    nodes = [
        {
            "id": "org_root",
            "name": "示例电商集团",
            "kind": "company",
            "parent_id": None,
            "active": True,
        },
        {
            "id": "org_ops",
            "name": "电商运营部",
            "kind": "department",
            "parent_id": "org_root",
            "active": True,
        },
    ]
    approvals = [
        {
            "id": "app_1",
            "kind": "membership",
            "target_id": "user_staff",
            "requested_by": "user_leader",
            "decided_by": "user_owner",
            "required_role": "boss",
            "node_id": "org_ops",
            "state": "approved",
            "created_at": "2026-12-17T00:00:00Z",
            "comment": "",
            "payload": {"node_id": "org_ops", "role": "leader", "remove": False},
        },
        {
            "id": "app_2",
            "kind": "user",
            "target_id": "user_staff",
            "requested_by": "user_admin",
            "decided_by": None,
            "required_role": "boss",
            "node_id": "org_root",
            "state": "pending",
            "created_at": "2026-12-17T00:01:00Z",
            "comment": "",
            "payload": {"password_hash": "secret", "active": True},
        },
        {
            "id": "app_3",
            "kind": "grant",
            "target_id": "doc_001",
            "requested_by": "user_staff",
            "decided_by": None,
            "required_role": "boss",
            "node_id": "org_ops",
            "state": "pending",
            "created_at": "2026-12-17T00:02:00Z",
            "comment": "",
            "payload": {"user_id": "user_staff", "effect": "allow", "can_download": False},
        },
        {
            "id": "app_4",
            "kind": "org",
            "target_id": "org_ops",
            "requested_by": "user_admin",
            "decided_by": None,
            "required_role": "boss",
            "node_id": "org_ops",
            "state": "pending",
            "created_at": "2026-12-17T00:03:00Z",
            "comment": "",
            "payload": {"name": "电商运营二部", "active": True},
        },
        {
            "id": "app_5",
            "kind": "document_policy",
            "target_id": "doc_001",
            "requested_by": "user_leader",
            "decided_by": "user_owner",
            "required_role": "boss",
            "node_id": "org_ops",
            "state": "approved",
            "created_at": "2026-12-17T00:04:00Z",
            "comment": "",
            "payload": {"scope": "org", "node_id": "org_ops", "level": 2, "ai_allowed": True},
        },
    ]
    store = SimpleNamespace(
        connection=nullcontext,
        admin_repo=SimpleNamespace(
            list_users_in_tenant=lambda _c, _tid: users,
            list_all_org_nodes=lambda _c, _tid: nodes,
            list_approvals=lambda _c, _tid: approvals,
        ),
        document_repo=SimpleNamespace(
            find_document_any=lambda _c, _tid, did: {"id": did, "title": "采购与供应商管理制度"}
        ),
        access=SimpleNamespace(can_read=lambda *_args, **_kwargs: True),
    )

    boss = _make_principal("user_owner", "owner", "公司老板", 3)
    items = {item["id"]: item for item in admin_service.list_approvals_for_principal(store, boss)}

    assert items["app_1"]["requested_by_name"] == "运营组长"
    assert items["app_1"]["requested_by_username"] == "leader"
    assert items["app_1"]["decided_by_name"] == "公司老板"
    assert items["app_1"]["title"] == "运营员工（staff）"
    assert items["app_1"]["payload"]["node_name"] == "电商运营部"

    assert items["app_2"]["requested_by_name"] == "系统管理员"
    assert items["app_2"]["payload"] == {"active": True, "reset_password": True}

    assert items["app_3"]["requested_by_name"] == "运营员工"
    assert items["app_3"]["title"] == "采购与供应商管理制度"
    assert items["app_3"]["payload"]["target_user_name"] == "运营员工（staff）"

    assert items["app_4"]["title"] == "电商运营部"
    assert items["app_5"]["payload"]["node_name"] == "电商运营部"


def test_knowledge_gaps_include_updated_by_display_identity():
    """验证知识缺口列表与更新接口透出处理人展示名与登录名。"""
    now = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)
    leader = _make_principal("user_leader", "leader", "运营组长", 2)
    question = "退货退款规则是什么"
    _, fp = knowledge_ops_service.normalize_gap_question(question)
    resolutions = {
        fp: {
            "question_fingerprint": fp,
            "status": "in_progress",
            "linked_document_id": "",
            "note": "补齐中",
            "updated_by": "user_admin",
            "updated_by_name": "系统管理员",
            "updated_by_username": "admin",
            "updated_at": now,
        }
    }
    store = SimpleNamespace(
        connection=nullcontext,
        knowledge_ops_repo=SimpleNamespace(
            list_gap_source_jobs=lambda _c, _tid: [
                {
                    "id": "job_1",
                    "tenant_id": "tenant_1",
                    "owner_id": "user_staff",
                    "node_id": "org_ops",
                    "kind": "ask",
                    "question": question,
                    "input_level": 1,
                    "result": {"answer_basis": "insufficient_evidence", "missing": ["缺规则"]},
                    "sources": [],
                    "unhelpful_count": 1,
                    "helpful_count": 0,
                    "reasons": ["缺依据"],
                    "created_at": now,
                }
            ],
            list_gap_resolutions=lambda _c, _tid: resolutions,
            upsert_gap_resolution=lambda _c, *, tenant_id, fingerprint, status, linked_document_id, note, updated_by: {
                "question_fingerprint": fingerprint,
                "status": status,
                "linked_document_id": linked_document_id,
                "note": note,
                "updated_by": updated_by,
                "updated_by_name": "运营组长",
                "updated_by_username": "leader",
                "updated_at": now,
            },
        ),
        access=SimpleNamespace(
            batch_sources_validity=lambda _c, _p, rows: {r["id"]: True for r in rows},
            audit=lambda *_args, **_kwargs: None,
        ),
    )

    gaps = knowledge_ops_service.list_knowledge_gaps(store, leader)
    assert len(gaps) == 1
    assert gaps[0]["updated_by_name"] == "系统管理员"
    assert gaps[0]["updated_by_username"] == "admin"

    updated = knowledge_ops_service.update_knowledge_gap(store, leader, fp, status="resolved")
    assert updated["updated_by_name"] == "运营组长"
    assert updated["updated_by_username"] == "leader"
