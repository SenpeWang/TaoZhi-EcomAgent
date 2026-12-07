"""记忆契约守卫（SDD）：单一名称、无兼容分支、无旧入口回流。"""
from __future__ import annotations

import inspect

import pytest

from taozhi.application.research.orchestration import build_lead_prompt
from taozhi.application.research.prompts import RESEARCH_PROMPTS
from taozhi.application.research.schemas import AutonomousAgentState
from taozhi.domain.interfaces.memory import ConversationMemory, MemoryStore
from taozhi.infrastructure.memory.store import LongTermMemoryStore


def test_removed_memory_methods_do_not_come_back():
    """旧方法名不得以别名或转发形式回流。"""
    for name in ("learn_rule", "get_rules", "query_facts", "search"):
        assert not hasattr(LongTermMemoryStore, name), name


def test_memory_ports_expose_exactly_one_name_per_concept():
    """端口只保留唯一名称，禁止同义方法并存。"""
    def public(cls):
        """返回类自身声明的公开方法名。"""
        return {name for name in vars(cls) if not name.startswith("_")}

    assert public(MemoryStore) == {"remember_fact", "recall_facts", "remember_rule", "recall_rules"}
    assert public(ConversationMemory) == {
        "get_followup_context", "store", "load_digest", "save_digest",
    }


def test_lead_prompt_parameters_have_no_fallback_defaults():
    """记忆与预算参数必须由调用方显式传入，禁止空串/None 兼容回退。"""
    parameters = inspect.signature(build_lead_prompt).parameters
    for name in ("memory_block", "working_block", "context_note", "evidence_total"):
        assert parameters[name].default is inspect.Parameter.empty, name


def test_prompt_catalog_declares_memory_layers():
    """Lead 与子智能体模板必须声明长期记忆、工作记忆与观测摘要段。"""
    lead = RESEARCH_PROMPTS.get("research.lead.decision")
    for token in ("{{memory_block}}", "{{working_block}}", "{{context_note}}", "working_steps"):
        assert token in (lead.user_template or ""), token
    subagent = RESEARCH_PROMPTS.get("research.subagent.step")
    for token in ("{{memory_block}}", "{{observations_digest}}"):
        assert token in (subagent.user_template or ""), token
    assert lead.version == "v3"
    assert RESEARCH_PROMPTS.get("research.context.compact").version == "v3"


def test_agent_state_has_no_recall_compat_flag():
    """召回开关只保留执行入口参数，不在图状态里再放一份。"""
    assert "memory_recall" not in AutonomousAgentState.__annotations__


class _Store:
    """记录召回调用的记忆库替身。"""

    def __init__(self, facts, calls):
        self._facts = facts
        self._calls = calls

    def recall_facts(self, **kwargs):
        """记录召回参数并返回预置事实。"""
        self._calls.append(kwargs)
        return list(self._facts)


class _Memory:
    """返回固定记忆库的适配器替身。"""

    def __init__(self, store, calls):
        self._store = store
        self._calls = calls

    def store(self, *, tenant_id):
        """记录租户并返回记忆库。"""
        self._calls.append(tenant_id)
        return self._store


def test_recall_long_term_is_single_entry_and_honors_switch(monkeypatch):
    """召回只在执行入口统一发生：关闭时不读库，开启时返回事实。"""
    from taozhi.application.research import graph

    calls: list = []
    memory = _Memory(_Store([{"subject": "保温杯", "predicate": "出厂价"}], calls), calls)
    monkeypatch.setattr(graph, "get_conversation_memory", lambda: memory)

    assert graph._recall_long_term(tenant_id="t", keyword="保温杯", memory_recall=False) == []
    assert calls == []

    facts = graph._recall_long_term(tenant_id="t", keyword="保温杯", memory_recall=True)
    assert facts and facts[0]["subject"] == "保温杯"
    assert calls[0] == "t"


def test_recall_long_term_degrades_when_store_raises(monkeypatch):
    """记忆库异常时召回降级为空列表，不阻断调研。"""
    from taozhi.application.research import graph

    class _Broken:
        """模拟不可用的记忆适配器。"""

        def store(self, *, tenant_id):
            """模拟记忆库不可用。"""
            raise RuntimeError("memory down")

    monkeypatch.setattr(graph, "get_conversation_memory", lambda: _Broken())
    assert graph._recall_long_term(tenant_id="t", keyword="保温杯", memory_recall=True) == []

def test_compaction_result_keeps_explicit_ids_per_layer():
    """压缩结果按层显式记录保留编号，禁止用字段名猜测类型。"""
    from taozhi.application.memory.compression import compact_evidence, compact_observations
    from taozhi.domain.context_budget import TokenProfile

    profile = TokenProfile(cjk_weight=1.0, other_chars_per_token=4.0)
    evidence = [{"evidence_id": f"e{index}", "role": "市场情报", "channel": "web",
                 "status": "ok", "summary": "摘要", "key_metrics": []} for index in (1, 2, 3)]
    result = compact_evidence(evidence, budget_tokens=2000, keep_recent=1,
                              excerpt_chars=20, profile=profile)
    assert result.to_dict()["kept_ids"] == ["e3"]

    observations = [{"step": index, "tool": "search_web", "status": "ok",
                     "data_count": index, "parameters": {"query": "词"}, "preview": "预览"}
                    for index in (1, 2, 3)]
    observed = compact_observations(observations, budget_tokens=2000, keep_recent=1,
                                    preview_chars=20, profile=profile)
    assert observed.to_dict()["kept_ids"] == ["step_3"]


def test_working_memory_accepts_only_task_id_field():
    """任务标识只认 task_id；旧 task_key 字段不得作为别名继续生效。"""
    from taozhi.application.memory.working import WorkingMemory

    memory = WorkingMemory(goal="保温杯")
    memory.update_from_turn(
        decision_reason="",
        outline=[],
        steering=[],
        tasks=[{"task_key": "legacy_task", "status": "done", "goal": "旧字段"}],
        evidence=[],
        open_questions=[],
    )
    assert memory.completed_tasks == []
