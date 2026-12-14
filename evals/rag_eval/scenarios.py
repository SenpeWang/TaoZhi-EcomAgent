"""会话安排与访问权限夹具验证，可离线执行。"""

from __future__ import annotations

from taozhi.domain.access import evaluate_read_permission
from taozhi.domain.entities import Principal
from taozhi.domain.roles import ROLE_LEVEL_LEADER, ROLE_LEVEL_STAFF


def conversation_turns(case: dict, conversation: str) -> list[tuple[str, str]]:
    """将前置问题分配到主会话或独立会话。"""
    scheduled = []
    for turn in case.get("turns", []):
        if isinstance(turn, str) and turn.strip():
            scheduled.append((turn, conversation))
            continue
        if (
            not isinstance(turn, dict)
            or set(turn) != {"question", "session"}
            or not isinstance(turn["question"], str)
            or not turn["question"].strip()
            or turn["session"] not in ("current", "other")
        ):
            raise ValueError("前置轮需要问题及所属会话")
        target = conversation + "-other" if turn["session"] == "other" else conversation
        scheduled.append((turn["question"], target))
    return scheduled


def evaluate_access_step(document: dict, step: dict) -> bool:
    """用现有角色和文档策略验证一项合成授权状态。"""
    role, level = {
        "staff": ("employee", ROLE_LEVEL_STAFF),
        "leader": ("leader", ROLE_LEVEL_LEADER),
    }[step["username"]]
    tenant, company = "access_fixture", "company"
    principal = Principal(
        id=step["username"],
        tenant_id=tenant,
        username=step["username"],
        display_name=step["username"],
        role_level=level,
        version=1,
        must_change=False,
        memberships=[{"role": role, "node_id": company}],
        nodes={company: {"id": company, "kind": "company"}},
    )
    status = step["grant"]
    if status not in (None, "allow", "deny"):
        raise ValueError("未知的授权状态")
    grant = {"effect": status, "can_read": status == "allow"} if status else None
    return evaluate_read_permission(
        principal,
        {**document, "tenant_id": tenant, "node_id": company, "state": "published"},
        grant,
    )
