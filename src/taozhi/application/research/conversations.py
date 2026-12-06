"""市场调研的会话查询、记忆展示、中途干预和删除。"""
from __future__ import annotations

import logging
from typing import Any

from taozhi.domain.access import RESTRICTED_QUESTION
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.entities import Principal
from taozhi.domain.privacy import redact

_LOG = logging.getLogger(__name__)


def list_research_conversations(store: Any, p: Principal) -> list[dict[str, Any]]:
    """列出用户个人的多轮市场调研会话摘要清单。"""
    with store.connection() as c:
        rows = store.list_research_conversation_summaries(c, p.tenant_id, p.id)
        valid = store.batch_sources_validity(c, p, rows)
        return [
            {
                "conversation_id": r["conversation_id"],
                "title": ((r["first_payload"] or {}).get("keyword") or r["title"])
                if valid[r["id"]] and r["first_state"] != "legacy" else RESTRICTED_QUESTION,
                "turns": r["turns"],
                "started_at": r["started_at"].isoformat() if r["started_at"] else "",
                "last_active": r["last_active"].isoformat() if r["last_active"] else "",
                "latest_state": r["latest_state"],
            }
            for r in rows
        ]


def get_research_conversation(store: Any, p: Principal, conversation_id: str) -> dict[str, Any]:
    """读取单个调研会话的全部轮次详情与长期记忆三元组。"""
    with store.connection() as c:
        rows = store.list_research_conversation_turns(c, p.tenant_id, p.id, conversation_id)
        if not rows:
            return {"conversation_id": conversation_id, "turns": [], "memory_facts": []}
        turns = []
        facts = {}
        for r in rows:
            pj = store.present_job(c, p, r, True)
            visible_result = pj["result"] or {}
            calc_elapsed = (
                round((r["finished_at"] - r["started_at"]).total_seconds(), 1)
                if r.get("finished_at") and r.get("started_at")
                else 0
            )
            pj["elapsed"] = visible_result.get("elapsed") or calc_elapsed
            if pj["state"] == "completed":
                subject = visible_result.get("keyword") or pj["question"]
                for item in visible_result.get("evidence_pool") or []:
                    if item.get("status") == "ok" and item.get("summary"):
                        role = agent_display_name(str(item.get("role") or "调研洞察"))
                        summary = str(item["summary"])[:300]
                        facts[(subject, role)] = {"subject": subject, "predicate": role, "object": summary if p.superuser else redact(summary)}
            turns.append(pj)
        first = turns[0]
        kw = first["question"] if first["restricted"] else (rows[0].get("payload") or {}).get("keyword") or first["question"]
    return {
        "conversation_id": conversation_id,
        "keyword": kw,
        "turns": turns,
        "memory_facts": list(facts.values())[-20:],
    }


def delete_research_conversation(store: Any, p: Principal, conversation_id: str) -> dict[str, str]:
    """删除个人调研会话及其全部任务与事件流记录。"""
    with store.connection() as c:
        store.delete_research_conversation_records(c, p.tenant_id, p.id, conversation_id)
        store.audit(c, p, "删除调研对话", conversation_id, p.root, 1)
    return {"message": "对话已成功删除"}
