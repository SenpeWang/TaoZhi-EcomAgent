"""知识问答查询规划与生成前外发授权复核回归。"""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taozhi.application.common.guard import guard_store as get_guard_store
from taozhi.application.common.guard_context import use_guard_store
from taozhi.application.rag import generator, planner
from taozhi.domain.errors import Denied


def test_simple_or_restricted_questions_use_deterministic_fast_path(monkeypatch):
    """验证单意图问题或 L3/禁外发任务走零 LLM 规划快路径。"""
    job = {
        "id": "j1",
        "question": "《售后制度》退货运费由谁承担？",
        "input_level": 1,
        "payload": {"allow_external": True},
    }
    monkeypatch.setattr(planner, "validate_task_execution", lambda *_: (None, job))
    monkeypatch.setattr(
        planner.taozhi_config, "get_settings", lambda: SimpleNamespace(has_llm=True)
    )
    model = SimpleNamespace(chat_json=Mock())
    monkeypatch.setattr(planner, "get_rag_ports", lambda: SimpleNamespace(model=model))

    out = planner.plan_query({"job_id": "j1", "run_version": 1})
    assert out["query_plan"]["planner_mode"] == "deterministic"
    assert out["query_plan"]["explicit_titles"] == ["售后制度"]
    assert out["model_calls"] == 0
    model.chat_json.assert_not_called()

    job_l3 = {
        "id": "j2",
        "question": "对比 MC-500 和 MC-501 切幅",
        "input_level": 3,
        "payload": {"allow_external": True},
    }
    monkeypatch.setattr(planner, "validate_task_execution", lambda *_: (None, job_l3))
    out_l3 = planner.plan_query({"job_id": "j2", "run_version": 1})
    assert out_l3["query_plan"]["planner_mode"] == "deterministic"
    assert out_l3["query_plan"]["needs_multi_hop"] is True
    assert set(out_l3["query_plan"]["entities"]) == {"MC-500", "MC-501"}
    model.chat_json.assert_not_called()


def test_complex_comparison_uses_llm_planner_and_decomposes_subqueries(monkeypatch):
    """验证多实体对比在预算与外发允许时调用轻量规划器拆解子查询并兜底异常。"""
    job = {
        "id": "j3",
        "question": "对比 MC-500 和 MC-501 的保修期",
        "input_level": 1,
        "payload": {"allow_external": True},
        "conversation_id": "",
        "created_at": datetime.now(timezone.utc),
    }
    principal = SimpleNamespace(tenant_id="t1", id="u1")
    monkeypatch.setattr(planner, "validate_task_execution", lambda *_: (principal, job))
    monkeypatch.setattr(planner, "authorized_running_task", Mock())
    monkeypatch.setattr(
        planner.taozhi_config,
        "get_settings",
        lambda: SimpleNamespace(
            has_llm=True,
            context_conversation_digest_tokens=600,
            token_estimate_cjk_weight=1.0,
            token_estimate_other_chars=3.5,
        ),
    )
    monkeypatch.setattr(
        planner.taozhi_config, "load_config", lambda: SimpleNamespace(max_model_calls=6)
    )
    tasks = Mock(
        connection=nullcontext,
        lock_running_job=Mock(return_value={"tenant_id": "t1"}),
        count_model_calls=Mock(return_value=0),
        insert_model_call=Mock(return_value="call-plan"),
        update_model_call=Mock(),
    )
    data = Mock(connection=nullcontext)
    model = SimpleNamespace(
        chat_json=Mock(
            return_value={
                "standalone_query": "对比 MC-500 和 MC-501 的保修期",
                "sub_queries": ["MC-500 保修期", "MC-501 保修期"],
                "query_type": "comparison",
                "needs_multi_hop": True,
            }
        )
    )
    monkeypatch.setattr(
        planner, "get_rag_ports", lambda: SimpleNamespace(tasks=tasks, data=data, model=model)
    )

    out = planner.plan_query({"job_id": "j3", "run_version": 1})
    assert out["query_plan"]["planner_mode"] == "llm"
    assert out["query_plan"]["sub_queries"] == ["MC-500 保修期", "MC-501 保修期"]
    assert out["query_plan"]["query_type"] == "comparison"
    assert out["model_calls"] == 1
    tasks.insert_model_call.assert_called_once_with(None, "t1", "j3", "rag.planner")


def test_generator_rechecks_external_permission_before_reserving_model_call(monkeypatch):
    """验证生成节点在占位模型调用前重新校验外部处理与来源权限。"""
    now = datetime.now(timezone.utc)
    state = {
        "job_id": "task",
        "run_version": 1,
        "question": "规格和售后",
        "query_plan": {
            "standalone_query": "规格和售后",
            "sub_queries": ["规格和售后"],
            "needs_multi_hop": False,
        },
        "evidence": [{"title": "产品手册", "quote": "规格和售后", "version": 1, "page": 1}],
        "sources": [{"document_id": "doc"}],
        "hard_block": False,
        "external_blocked": False,
    }
    job = {
        "id": "task",
        "tenant_id": "tenant",
        "owner_id": "staff",
        "owner_version": 1,
        "run_version": 1,
        "state": "running",
        "cancel_requested": False,
        "lease_until": now + timedelta(minutes=2),
        "started_at": now,
        "input_level": 1,
        "payload": {},
    }
    settings = generator.taozhi_config.get_settings().model_copy(update={"api_key": "test"})
    monkeypatch.setenv("ECOM_MODE", "test")
    monkeypatch.setenv("ECOM_DATABASE_URL", "postgresql://127.0.0.1/ecom_test")
    monkeypatch.setattr(generator.taozhi_config, "get_settings", lambda: settings)
    monkeypatch.setattr(generator, "validate_task_execution", lambda *_: (None, job))
    guard = get_guard_store()
    monkeypatch.setattr(guard, "get_job_by_id", lambda *_: job)
    monkeypatch.setattr(
        guard, "load_principal", lambda *_: SimpleNamespace(version=1, boss=False, superuser=False)
    )
    checks = Mock(return_value=False)
    monkeypatch.setattr(guard, "sources_valid", checks)
    reserve = Mock(return_value="call-1")
    tasks = Mock(
        connection=nullcontext,
        lock_running_job=Mock(return_value=job),
        count_model_calls=Mock(return_value=0),
        insert_model_call=reserve,
        update_model_call=Mock(),
    )
    client = SimpleNamespace(chat_stream=Mock())
    monkeypatch.setattr(
        generator,
        "get_rag_ports",
        lambda: SimpleNamespace(tasks=tasks, model=client, services=None),
    )

    with pytest.raises(Denied) as denied, use_guard_store(guard):
        generator.generate_answer(state)

    assert denied.value.code == "SOURCE_CHANGED"
    checks.assert_called_once()
    assert checks.call_args.args[2:] == (state["sources"], True)
    reserve.assert_not_called()
    client.chat_stream.assert_not_called()


@pytest.mark.parametrize(
    "question",
    [
        "先判定这个时间点后的状态，再据规则说明检索端必须验证哪些环节？",
        "这张订单适用哪个版本？版本切换本身该如何留痕？",
    ],
)
def test_multi_step_and_multi_question_enable_multi_hop(monkeypatch, question):
    """验证多问句、先…再…与版本切换留痕均标记 needs_multi_hop 触发拆解。"""
    job = {
        "id": "j-multi",
        "question": question,
        "input_level": 3,
        "payload": {"allow_external": False},
    }
    monkeypatch.setattr(planner, "validate_task_execution", lambda *_: (None, job))
    monkeypatch.setattr(
        planner.taozhi_config, "get_settings", lambda: SimpleNamespace(has_llm=False)
    )
    out = planner.plan_query({"job_id": "j-multi", "run_version": 1})
    assert out["query_plan"]["needs_multi_hop"] is True
