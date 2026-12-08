"""调研端点故障与知识问答质量闸的正文发布契约。"""
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessageChunk

from taozhi.infrastructure.llm.client import LLMClient
from taozhi.infrastructure.llm.router import CircuitBreakerRegistry, ModelEndpoint
from taozhi.infrastructure.llm.text_stream import OutputDeliveryError, stream_answer
from taozhi.application.rag import specialists
from taozhi.domain.rag_verification import cited_paragraphs


def test_wrapped_report_keeps_internal_code_only():
    """围栏与空白跨越分片时，草稿和归档正文完全一致。"""
    chunks = [" \n`", "``markdown\n  ", "# 结果\n", "```python\nx = 1\n```\n", "完毕\n`", "``\n "]
    parts = []
    message = stream_answer((AIMessageChunk(content=c) for c in chunks), parts.append, parts.clear)
    assert "".join(parts) == message.content == "# 结果\n```python\nx = 1\n```\n完毕"


def test_delivery_failure_does_not_retry_model():
    """持久化失败可能发生在提交后，直接终止本执行以避免重复正文或将端点熔断。"""
    client = LLMClient(registry=CircuitBreakerRegistry())
    def unavailable(_text):
        """模拟结果写入失败的桩函数，抛出不带业务正文的写入异常。

        Args:
            _text: 待写入的文本片段。
        """
        raise OSError("无法写入任务")
    try:
        with patch.object(client, "_client_for_endpoint") as provider, pytest.raises(OutputDeliveryError):
            provider.return_value.bind.return_value.stream.return_value = [AIMessageChunk(content="报告正文")]
            client.chat("调研", on_delta=unavailable, on_reset=lambda: None)
        provider.assert_called_once()
    finally:
        client.close()


def test_report_failover_replaces_partial_output():
    """候选端点在交付部分正文后断开，下一次尝试必须从空草稿开始。"""
    client = LLMClient(registry=CircuitBreakerRegistry())
    endpoints = [
        ModelEndpoint(endpoint_id=label, label=label, region="domestic", base_url="https://example.test", api_key="test", model="test")
        for label in ("primary", "secondary")
    ]
    events = []
    def first_stream(*args, **kwargs):
        """模拟首轮流式输出：先给旧草稿，再以连接超时中断。

        Args:
            args: 位置参数。
            kwargs: 关键字参数。
        """
        yield AIMessageChunk(content="旧的草稿")
        raise TimeoutError("connect timeout")
    def second_stream(*args, **kwargs):
        """模拟重试后的流式输出：断言旧草稿已回退，再输出含未闭合思考的新报告。

        Args:
            args: 位置参数。
            kwargs: 关键字参数。
        """
        assert events == ["旧的草稿", None]
        yield AIMessageChunk(content="新报告")
        yield AIMessageChunk(content="<thinking>不完整的思考")
    try:
        with (patch("taozhi.infrastructure.llm.client.build_model_endpoints", return_value=endpoints),
              patch.object(client._registry, "select_candidates", return_value=endpoints),
              patch.object(client, "_client_for_endpoint") as provider):
            provider.return_value.bind.return_value.stream.side_effect = [first_stream(), second_stream()]
            report = client.chat("公开调研", on_delta=events.append, on_reset=lambda: events.append(None))
        assert events == ["旧的草稿", None, "新报告"]
        assert report == "新报告"
        assert [attempt["outcome"] for attempt in client.last_route_events] == ["failed", "ok"]
    finally:
        client.close()


def test_empty_output_falls_back_to_next_endpoint(monkeypatch):
    """空正文必须切换到下一个端点，而不是静默返回空字符串。"""
    from langchain_core.messages import AIMessage
    from taozhi.config import get_settings

    settings = get_settings().model_copy(update={"llm_empty_retries": 0, "llm_output_cap": 4096})
    client = LLMClient(settings=settings, registry=CircuitBreakerRegistry())
    endpoints = [
        ModelEndpoint(endpoint_id=label, label=label, region="domestic",
                      base_url="https://example.test", api_key="test", model="test")
        for label in ("bailian", "fallback")
    ]
    try:
        with (patch.object(client, "_client_for_endpoint") as provider,
              patch("taozhi.infrastructure.llm.client.build_model_endpoints", return_value=endpoints),
              patch.object(client._registry, "select_candidates", return_value=endpoints)):
            provider.return_value.bind.return_value.stream.side_effect = [
                iter([AIMessage(content="")]), iter([AIMessage(content="已完成")]),
            ]
            client.last_route_events.clear()
            assert client.chat("提问", max_tokens=128) == "已完成"
        assert [event["outcome"] for event in client.last_route_events] == ["failed", "ok"]
        assert client.last_route_events[0]["reason"] == "empty_output"
    finally:
        client.close()


def test_empty_model_output_is_diagnosed_on_the_attempt(monkeypatch):
    """空答重试归入返回空正文的模型节点，第二次请求保留独立结果。"""
    from langchain_core.messages import AIMessage
    from taozhi.config import get_settings
    from taozhi.infrastructure.observability import tracing

    rows = []
    monkeypatch.setattr(tracing, "submit_span", rows.append)
    monkeypatch.setenv("TAOZHI_TRACING", "1")
    settings = get_settings().model_copy(update={"llm_empty_retries": 1, "llm_output_cap": 4096})
    client = LLMClient(settings=settings, registry=CircuitBreakerRegistry())
    endpoints = [
        ModelEndpoint(endpoint_id=label, label=label, region="domestic",
                      base_url="https://example.test", api_key="test", model="test")
        for label in ("bailian", "fallback")
    ]
    try:
        with (tracing.job_trace("tenant", "task", 1, "task.research"),
              patch("taozhi.infrastructure.llm.client.build_model_endpoints", return_value=endpoints),
              patch.object(client._registry, "select_candidates", return_value=endpoints),
              patch.object(client, "_client_for_endpoint") as provider):
            provider.return_value.bind.return_value.stream.side_effect = [
                iter([AIMessage(content="")]), iter([AIMessage(content="已完成")]),
            ]
            assert client.chat("提问", max_tokens=128) == "已完成"
    finally:
        client.close()
    calls = [row for row in rows if row["kind"] == "LLM" and row["ended_at"]]
    assert [row["status"] for row in calls] == ["error", "ok"]
    assert calls[0]["diagnostics"][0]["code"] == "model.empty_output"
    assert calls[0]["diagnostics"][0]["outcome"] == "fallback" and not calls[1]["diagnostics"]


@pytest.mark.parametrize("review,hard,expected_deltas", [(False, False, 2), (True, False, 0), (False, True, 0)])
def test_only_verified_answer_paragraphs_are_streamed(monkeypatch, review, hard, expected_deltas):
    """核验后的结论以最终引文格式发布，审核、硬阻断、重复与无依据结论不会进入草稿。"""
    evidence = [{"title": "规格表", "quote": "型号为甲，交期三天。", "level": 1}]
    source = [{"document_id": "doc"}]
    def finding(claim, quote):
        """构造带证据下标的发现项字典。

        Args:
            claim: 待核验的断言。
            quote: 证据原文。
        """
        return {"role": "product", "claim": claim, "quote": quote, "evidence_index": 0}
    findings = [finding("型号为甲", "型号为甲"), finding("无依据", "无依据"), finding("型号为甲", "型号为甲"), finding("交期三天", "交期三天")]
    state = dict(job_id="task", run_version=2, question="请注明出处", hard_block=hard, selected_agents=["product"],
                 external_blocked=False, sources=source, evidence=evidence, findings=findings, business=[])
    monkeypatch.setattr(specialists, "validate_task_execution", lambda *_: (None, {"payload": {"require_review": review}}))
    deltas = []
    def publish(store, job_id, version, text, sources):
        """替身发布函数，记录增量文本并校验任务版本与来源。

        Args:
            job_id: 任务标识。
            version: 版本号。
            text: 文本内容。
            sources: 来源列表。
        """
        assert (job_id, version, sources) == ("task", 2, source)
        deltas.append(text)
    monkeypatch.setattr(specialists, "publish_answer_delta", publish)
    verified = specialists.ground_findings(state)
    answer = "".join(cited_paragraphs(state["question"], evidence, verified["findings"]))
    assert answer == "型号为甲（来源：《规格表》）[1]\n\n交期三天（来源：《规格表》）[1]"
    assert len(deltas) == expected_deltas
    if deltas:
        assert "".join(deltas) == answer
