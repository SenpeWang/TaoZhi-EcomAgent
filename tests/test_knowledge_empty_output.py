"""空输出核验降级：只发布人工核对原文，不因空输出中断。"""

from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from taozhi.application.rag import generator, publication
from taozhi.application.rag.execution import _build_question_result


def _document(identifier: str, quote: str) -> dict:
    """构造单条合成证据文档。"""
    return {
        "document_id": identifier,
        "chunk_id": identifier,
        "version": 1,
        "page": 1,
        "level": 1,
        "title": "合成售后政策",
        "quote": quote,
    }


def _knowledge_state(monkeypatch) -> dict:
    """构造空输出核验降级场景的状态夹具。"""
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
            _document("wrong-model", "B2 线下门店保修一年。"),
            _document("wrong-channel", "A1 线上订单保修六个月。"),
            _document("applicable", "A1 线下门店保修三个月，但仅限持购买凭证的客户。"),
        ],
    }


def test_empty_generator_output_publishes_manual_excerpt(monkeypatch):
    """生成模型空输出时给出人工核对原文与处理建议，不报错中断。"""
    state = _knowledge_state(monkeypatch)
    settings = generator.taozhi_config.get_settings().model_copy(update={"api_key": "fixture"})
    config = replace(generator.taozhi_config.load_config(), max_model_calls=1, quote_max_chars=1200)
    for mod in (generator, publication):
        monkeypatch.setattr(mod.taozhi_config, "get_settings", lambda: settings)
        monkeypatch.setattr(mod.taozhi_config, "load_config", lambda: config)
        monkeypatch.setattr(mod, "authorized_running_task", Mock())
    tasks = Mock()
    tasks.connection = nullcontext
    tasks.count_model_calls = Mock(return_value=0)
    tasks.lock_running_job = Mock(return_value={"tenant_id": "tenant"})
    tasks.insert_model_call = Mock(return_value="call")
    tasks.update_model_call = Mock()
    client = SimpleNamespace(chat_stream=Mock(return_value=iter([])), chat=Mock(return_value=""))
    ports = SimpleNamespace(tasks=tasks, model=client, services=None)
    monkeypatch.setattr(generator, "get_rag_ports", lambda: ports)
    monkeypatch.setattr(publication, "get_rag_ports", lambda: ports)

    state.update(generator.generate_answer(state))
    assert state["verification_issue"] == "model_empty_output"
    state.update(publication.verify_and_finalize(state))
    result = _build_question_result(state)
    assert result["answer_basis"] == "source_excerpt"
    assert "自动核验未提取到可引用原文" in result["guidance"]
    assert state["evidence"][2]["quote"] + " [3]" in result["answer"]
