"""空输出核验降级：只发布人工核对原文，不因缺映射中断。"""

from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from taozhi.application.rag import publication, specialists
from taozhi.application.rag.execution import _build_question_result


def _document(identifier: str, quote: str) -> dict:
    """构造单条合成证据文档。

    Args:
        identifier: 证据标识。
        quote: 证据原文。

    Returns:
        证据文档字典。
    """
    return {"document_id": identifier, "chunk_id": identifier, "version": 1, "page": 1,
            "level": 1, "title": "合成售后政策", "quote": quote}


def _knowledge_state(monkeypatch) -> dict:
    """构造空输出核验降级场景的状态夹具。

    Args:
        monkeypatch: pytest 补丁夹具。

    Returns:
        含任务上下文与合成证据的图状态。
    """
    job = {"input_level": 1, "payload": {"require_review": True, "allow_public_reference": True}}
    for module in (publication, specialists):
        monkeypatch.setattr(module, "validate_task_execution", lambda *_: (None, job))
    return {
        "job_id": "test-job", "run_version": 1, "question": "A1 线下门店保修多久？",
        "selected_agents": ["after_sales"], "usage": [], "model_calls": 0,
        "hard_block": False, "external_blocked": False, "business": [], "sources": [],
        "evidence": [
            _document("wrong-model", "B2 线下门店保修一年。"),
            _document("wrong-channel", "A1 线上订单保修六个月。"),
            _document("applicable", "A1 线下门店保修三个月，但仅限持购买凭证的客户。"),
        ],
    }


def test_empty_specialist_output_publishes_manual_excerpt(monkeypatch):
    """核验模型空输出时给出人工核对指引，而不是任务 KeyError。

    Args:
        monkeypatch: pytest 补丁夹具。
    """
    state = _knowledge_state(monkeypatch)
    settings = specialists.taozhi_config.get_settings().model_copy(update={"api_key": "fixture"})
    config = replace(specialists.taozhi_config.load_config(), max_model_calls=1)
    monkeypatch.setattr(specialists.taozhi_config, "get_settings", lambda: settings)
    monkeypatch.setattr(specialists.taozhi_config, "load_config", lambda: config)
    monkeypatch.setattr(specialists, "authorized_running_task", Mock())
    tasks = Mock()
    tasks.connection = nullcontext
    tasks.count_model_calls = Mock(return_value=0)
    tasks.lock_running_job = Mock(return_value={"tenant_id": "tenant"})
    tasks.insert_model_call = Mock(return_value="call")
    tasks.update_model_call = Mock()
    client = Mock()
    client.chat_json.return_value = {"findings": [], "missing": []}
    monkeypatch.setattr(specialists, "get_rag_ports", lambda: SimpleNamespace(tasks=tasks, model=client))

    state.update(specialists.run_specialists(state))
    assert state["verification_issue"] == "model_empty_output"
    state.update(specialists.ground_findings(state))
    state.update(publication.draft_answer(state))
    result = _build_question_result(state)
    assert result["answer_basis"] == "source_excerpt"
    assert "自动核验未提取到可引用原文" in result["guidance"]
    assert state["evidence"][2]["quote"] + " [3]" in result["answer"]