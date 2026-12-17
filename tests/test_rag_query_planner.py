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


def test_rule_and_figure_query_adds_figure_subquery_and_generator_retries_before_first_token(
    monkeypatch,
):
    """规则加图表复合问句应拆出定向图表子查询；生成首包前异常在富余预算下重试一次。"""
    job = {
        "id": "j-fig",
        "question": "《库存盘点与差异处理制度》的批次核对业务评审需要同时说明适用条件，并根据图01给出第二组的数据复核。",
        "input_level": 3,
        "payload": {"allow_external": False},
    }
    monkeypatch.setattr(planner, "validate_task_execution", lambda *_: (None, job))
    monkeypatch.setattr(
        planner.taozhi_config, "get_settings", lambda: SimpleNamespace(has_llm=False)
    )
    planned = planner.plan_query({"job_id": "j-fig", "run_version": 1})
    assert planned["query_plan"]["needs_multi_hop"] is True
    assert len(planned["query_plan"]["sub_queries"]) == 2
    assert "图01" in planned["query_plan"]["sub_queries"][1]

    settings = SimpleNamespace(
        has_llm=True,
        api_key="fixture",
        strong_model="",
        context_evidence_budget_tokens=2000,
        context_conversation_digest_tokens=400,
        token_estimate_cjk_weight=1.0,
        token_estimate_other_chars=3.5,
    )
    config = SimpleNamespace(max_model_calls=6, quote_max_chars=1200)
    monkeypatch.setattr(generator.taozhi_config, "get_settings", lambda: settings)
    monkeypatch.setattr(generator.taozhi_config, "load_config", lambda: config)
    gen_job = {
        "id": "j-gen",
        "tenant_id": "t1",
        "input_level": 1,
        "created_at": datetime.now(timezone.utc),
        "payload": {"allow_external": True},
    }
    monkeypatch.setattr(generator, "validate_task_execution", lambda *_: (None, gen_job))
    monkeypatch.setattr(generator, "authorized_running_task", Mock())
    monkeypatch.setattr(generator, "publish_answer_delta", Mock())

    attempts = {"n": 0}

    def _flaky_stream(*args, **kwargs):
        """首次调用在首包前抛出异常，第二次正常产出正文。"""
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise TimeoutError("transient")
        return iter(["结论正确 [1]。"])

    tasks = Mock(
        connection=nullcontext,
        lock_running_job=Mock(return_value={"tenant_id": "t1"}),
        count_model_calls=Mock(return_value=1),
        insert_model_call=Mock(return_value="call-gen"),
        update_model_call=Mock(),
    )
    client = SimpleNamespace(chat_stream=Mock(side_effect=_flaky_stream))
    monkeypatch.setattr(
        generator,
        "get_rag_ports",
        lambda: SimpleNamespace(tasks=tasks, model=client, services=None),
    )
    out = generator.generate_answer(
        {
            "job_id": "j-gen",
            "run_version": 1,
            "question": "规则是什么？",
            "query_plan": {"standalone_query": "规则是什么？", "needs_multi_hop": False},
            "evidence": [{"title": "手册", "version": 1, "page": 1, "quote": "规则正确"}],
            "sources": [],
            "hard_block": False,
            "external_blocked": False,
            "degraded": {},
            "usage": [],
            "model_calls": 0,
        }
    )
    assert attempts["n"] == 2
    assert out["draft_answer"] == "结论正确 [1]。"
    assert not out.get("verification_issue")


def _stream_test_setup(monkeypatch, chat_stream_impl):
    """构造流式生成节点回归测试所需的最小配置、任务与端口桩对象。"""
    settings = SimpleNamespace(
        has_llm=True,
        api_key="fixture",
        strong_model="",
        context_evidence_budget_tokens=2000,
        context_conversation_digest_tokens=400,
        token_estimate_cjk_weight=1.0,
        token_estimate_other_chars=3.5,
    )
    config = SimpleNamespace(max_model_calls=6, quote_max_chars=1200)
    monkeypatch.setattr(generator.taozhi_config, "get_settings", lambda: settings)
    monkeypatch.setattr(generator.taozhi_config, "load_config", lambda: config)
    gen_job = {
        "id": "j-stream",
        "tenant_id": "t1",
        "input_level": 1,
        "created_at": datetime.now(timezone.utc),
        "payload": {"allow_external": True},
    }
    monkeypatch.setattr(generator, "validate_task_execution", lambda *_: (None, gen_job))
    monkeypatch.setattr(generator, "authorized_running_task", Mock())
    published_deltas: list[str] = []
    publish_delta = Mock(side_effect=lambda _s, _j, _v, txt, _src: published_deltas.append(txt))
    withdraw_delta = Mock()
    monkeypatch.setattr(generator, "publish_answer_delta", publish_delta)
    monkeypatch.setattr(generator, "publish_report_delta", withdraw_delta)
    tasks = Mock(
        connection=nullcontext,
        lock_running_job=Mock(return_value={"tenant_id": "t1"}),
        count_model_calls=Mock(return_value=1),
        insert_model_call=Mock(return_value="call-stream"),
        update_model_call=Mock(),
    )
    client = SimpleNamespace(chat_stream=Mock(side_effect=chat_stream_impl))
    monkeypatch.setattr(
        generator,
        "get_rag_ports",
        lambda: SimpleNamespace(tasks=tasks, model=client, services=None),
    )
    state = {
        "job_id": "j-stream",
        "run_version": 1,
        "question": "规则是什么？",
        "query_plan": {"standalone_query": "规则是什么？", "needs_multi_hop": False},
        "evidence": [{"title": "手册", "version": 1, "page": 1, "quote": "规则正确"}],
        "sources": [],
        "hard_block": False,
        "external_blocked": False,
        "degraded": {},
        "usage": [],
        "model_calls": 0,
    }
    return state, client, publish_delta, withdraw_delta, published_deltas


def test_generate_answer_coalesces_stream_deltas_while_flushing_first_token(monkeypatch):
    """验证流式生成首包立即刷盘、后续短增量按批量合并提交，显著压降写库次数。"""
    tokens = ["首"] + [f"片{i}" for i in range(1, 14)] + ["[1]"]

    def _fast_tokens(*args, **kwargs):
        """连续吐出 15 个短流式片段。"""
        return iter(tokens)

    state, _, publish_delta, withdraw_delta, published_deltas = _stream_test_setup(
        monkeypatch, _fast_tokens
    )
    out = generator.generate_answer(state)
    expected = "".join(tokens)
    assert out["draft_answer"] == expected
    assert out["draft_streamed"] is True
    assert published_deltas[0] == "首"
    assert "".join(published_deltas) == expected
    assert publish_delta.call_count <= 3
    withdraw_delta.assert_not_called()


def test_generate_answer_does_not_retry_after_first_token_streamed(monkeypatch):
    """验证流式输出首包后中途中断时立即撤回草稿且不再误触发二次重试。"""

    def _midstream_fail(*args, **kwargs):
        """吐出首段文本后在中途抛出超时异常。"""
        yield "第一段"
        raise TimeoutError("midstream")

    state, client, publish_delta, withdraw_delta, _ = _stream_test_setup(
        monkeypatch, _midstream_fail
    )
    out = generator.generate_answer(state)
    assert client.chat_stream.call_count == 1
    assert publish_delta.call_count == 1
    withdraw_delta.assert_called_once_with(None, "j-stream", 1, None)
    assert out["verification_issue"] == "model_unavailable"
    assert out["draft_answer"] == ""


def test_rag_diagnostic_codes_registered_in_catalog():
    """验证 RAG 链路使用的全部分类诊断码均已登记在领域封闭目录中。"""
    from taozhi.domain.trace_diagnostic import CATALOG

    required = {
        "context.plan_query",
        "model.general_fallback",
        "rag.planner",
        "rag.generator",
        "rag.repair",
        "rag.general_knowledge",
    }
    assert required.issubset(CATALOG.keys())
