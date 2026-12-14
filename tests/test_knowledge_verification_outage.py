"""生成模型无法调用时，只将与问题匹配的授权原文交给人工核对。"""

from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taozhi.application.rag import generator, publication
from taozhi.application.rag.execution import _build_question_result


@pytest.fixture
def knowledge_state(monkeypatch):
    """构造降级场景的知识状态夹具，含三条合成证据与任务上下文。"""

    def document(identifier, quote):
        """构造单条合成证据文档字典。"""
        return {
            "document_id": identifier,
            "chunk_id": identifier,
            "version": 1,
            "page": 1,
            "level": 1,
            "title": "合成售后政策",
            "quote": quote,
        }

    job = {"input_level": 1, "payload": {"require_review": True, "allow_public_reference": True}}
    for module in (publication, generator):
        monkeypatch.setattr(module, "validate_task_execution", lambda *_: (None, job))
    return {
        "job_id": "test-job",
        "run_version": 1,
        "question": "A1 线下门店保修多久？",
        "query_plan": {
            "standalone_query": "A1 线下门店保修多久？",
            "sub_queries": ["A1 线下门店保修多久？"],
        },
        "usage": [],
        "model_calls": 0,
        "hard_block": False,
        "external_blocked": False,
        "sources": [],
        "evidence": [
            document("wrong-model", "B2 线下门店保修一年。"),
            document("wrong-channel", "A1 线上订单保修六个月。"),
            document("applicable", "A1 线下门店保修三个月，但仅限持购买凭证的客户。"),
        ],
    }


@pytest.mark.parametrize(
    "mode,issue,action,calls",
    [
        ("unconfigured", "model_unconfigured", "联系管理员配置", 0),
        ("budget_before", "budget_exhausted", "聚焦一个问题", 0),
        ("budget_locked", "budget_exhausted", "聚焦一个问题", 0),
        ("failed", "model_unavailable", "模型服务恢复", 1),
    ],
)
def test_unavailable_generator_publishes_only_relevant_excerpts(
    monkeypatch, knowledge_state, mode, issue, action, calls
):
    """验证模型不可用时只发布相关原文摘录，并按中断原因给出处理建议。"""
    settings = generator.taozhi_config.get_settings().model_copy(
        update={"api_key": "" if mode == "unconfigured" else "fixture"}
    )
    config = replace(generator.taozhi_config.load_config(), max_model_calls=1, quote_max_chars=1200)
    for mod in (generator, publication):
        monkeypatch.setattr(mod.taozhi_config, "get_settings", lambda: settings)
        monkeypatch.setattr(mod.taozhi_config, "load_config", lambda: config)
        monkeypatch.setattr(mod, "authorized_running_task", Mock())
    counts = {"budget_before": [1], "budget_locked": [0, 1]}.get(mode, [0, 0])
    reserve = Mock(return_value="call")
    tasks = Mock()
    tasks.connection = nullcontext
    tasks.count_model_calls = Mock(side_effect=counts)
    tasks.lock_running_job = Mock(return_value={"tenant_id": "tenant"})
    tasks.insert_model_call = reserve
    tasks.update_model_call = Mock()

    def _raise_stream(*args, **kwargs):
        """模拟流式接口超时失败。"""
        raise TimeoutError("合成模型请求超时")

    client = SimpleNamespace(
        chat_stream=Mock(side_effect=_raise_stream), chat=Mock(return_value="")
    )
    ports = SimpleNamespace(tasks=tasks, model=client, services=None)
    monkeypatch.setattr(generator, "get_rag_ports", lambda: ports)
    monkeypatch.setattr(publication, "get_rag_ports", lambda: ports)

    state = knowledge_state
    state.update(generator.generate_answer(state))
    state.update(publication.verify_and_finalize(state))
    result = _build_question_result(state)
    assert state["verification_issue"] == issue and action in result["guidance"]
    assert result["answer_basis"] == "source_excerpt" and "自动核验未完成" in result["answer"]
    assert state["review"] and result["missing"] and not result["public_sources"]
    assert result["model_calls"] == reserve.call_count == client.chat_stream.call_count == calls
    assert [citation["cited"] for citation in result["citations"]] == [False, False, True]
    assert state["evidence"][2]["quote"] + " [3]" in result["answer"]
    assert "一年" not in result["answer"] and "六个月" not in result["answer"]


@pytest.mark.parametrize(
    "question,blocked,issue,basis",
    [
        ("C3 线下门店保修多久？", False, True, "insufficient_evidence"),
        ("什么是 USB PD？", False, True, "public_reference"),
        ("什么是 USB PD？", True, False, "public_reference"),
        ("A1 线下门店保修多久？", False, False, "insufficient_evidence"),
    ],
)
def test_unrelated_or_reviewed_candidates_remain_uncited(
    knowledge_state, question, blocked, issue, basis
):
    """验证无关候选不被引用，结论退回资料不足或公开参考。"""
    state = knowledge_state
    state.update(question=question, external_blocked=blocked, missing=[])
    if issue:
        state["verification_issue"] = "model_unavailable"
    state.update(publication.verify_and_finalize(state))
    result = _build_question_result(state)
    assert result["answer_basis"] == basis and not any(
        item["cited"] for item in result["citations"]
    )
    assert all(item["quote"] not in result["answer"] for item in state["evidence"])


def test_distinct_policy_rows_cannot_combine_into_a_manual_reference(knowledge_state):
    """验证不同政策条款不能拼接成人工参考结论。"""
    state = knowledge_state
    state.update(verification_issue="model_unavailable", missing=[])
    state["evidence"][2]["quote"] = "A1 线下门店提供清洁服务。\nB2 线下门店保修三个月。"
    state.update(publication.verify_and_finalize(state))
    assert state["answer_basis"] == "insufficient_evidence" and not state["excerpt_indices"]


def test_verified_answer_retains_valid_citations_only(monkeypatch, knowledge_state):
    """验证模型返回受原文支撑的答复时保留有效引用标号。"""
    state = knowledge_state
    quote = state["evidence"][2]["quote"]
    state.update(draft_answer=f"{quote} [3]", draft_streamed=False, missing=[])
    monkeypatch.setattr(
        publication.taozhi_config, "get_settings", lambda: SimpleNamespace(has_llm=False)
    )
    monkeypatch.setattr(publication, "publish_answer_delta", Mock())
    monkeypatch.setattr(publication, "get_rag_ports", lambda: SimpleNamespace(services=None))
    state.update(publication.verify_and_finalize(state))
    result = _build_question_result(state)
    assert result["answer_basis"] == "internal_evidence" and result["answer"] == f"{quote} [3]"
    assert state["excerpt_indices"] == [] and [doc["cited"] for doc in result["citations"]] == [
        False,
        False,
        True,
    ]
