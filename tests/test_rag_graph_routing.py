"""按实际 LangGraph v4 节点验证知识问答的查询规划、补查、授权门禁、流式生成与防幻觉定稿。"""

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from taozhi.application.rag import generator, planner, publication, retrieval, workflow
from taozhi.application.rag.execution import _build_question_result
from taozhi.infrastructure.memory import service as memory_service
from taozhi.infrastructure.persistence.database import database_connection
from taozhi.infrastructure.persistence.job_repo import conversation_question_reference


def _document(chunk_id="primary", *, allowed=True, score=0.1, rerank_score=None, quote="型号甲"):
    """构造检索命中文档字典。

    Args:
        chunk_id: 切片标识。
        allowed: 是否允许 AI 使用。
        score: 融合检索分数。
        rerank_score: 精排分数。
        quote: 文档正文片段。
    """
    return {
        "kind": "document",
        "document_id": chunk_id,
        "chunk_id": chunk_id,
        "version": 1,
        "acl_version": 1,
        "tenant_id": "tenant",
        "title": "规格表",
        "quote": quote,
        "level": 1,
        "ai_allowed": allowed,
        "score": score,
        "rerank_score": rerank_score,
        "page": 1,
    }


@pytest.fixture
def rag(monkeypatch):
    """运行真实 v4 编译图和检查点，仅替换数据库、检索及模型依赖。"""
    job = {
        "id": "job",
        "question": "资料说明",
        "input_level": 1,
        "payload": {},
        "created_at": datetime.now(timezone.utc),
    }
    principal = SimpleNamespace(id="owner", tenant_id="tenant", boss=False, superuser=False)
    for module in (planner, retrieval, generator, publication):
        monkeypatch.setattr(module, "validate_task_execution", lambda *_: (principal, job))
    cfg = SimpleNamespace(
        adaptive_hyde=True,
        hyde_rerank_threshold=0.65,
        max_model_calls=6,
        quote_max_chars=1200,
    )
    monkeypatch.setattr(retrieval, "load_config", lambda: cfg)
    monkeypatch.setattr(planner.taozhi_config, "load_config", lambda: cfg)
    monkeypatch.setattr(generator.taozhi_config, "load_config", lambda: cfg)
    monkeypatch.setattr(publication.taozhi_config, "load_config", lambda: cfg)

    search = Mock(return_value=[_document()])
    search_multi = Mock(return_value=[_document()])
    hyde = Mock(return_value=None)
    data = SimpleNamespace(
        connection=nullcontext,
        search_documents=search,
        search_documents_multi=search_multi,
        sources_valid=lambda *args, **kwargs: True,
        conversation_question_reference=lambda *args, **kwargs: None,
    )
    tasks = SimpleNamespace(
        connection=nullcontext,
        count_model_calls=lambda *args, **kwargs: 0,
        lock_running_job=lambda *args, **kwargs: job,
        insert_model_call=lambda *args, **kwargs: "call",
        update_model_call=lambda *args, **kwargs: None,
    )
    model = SimpleNamespace(
        chat=Mock(return_value=""),
        chat_stream=Mock(return_value=iter([])),
        chat_json=Mock(return_value={}),
    )
    ports = SimpleNamespace(data=data, tasks=tasks, model=model, services=None)
    for module in (planner, retrieval, generator, publication):
        monkeypatch.setattr(module, "get_rag_ports", lambda: ports)
        if hasattr(module, "taozhi_config"):
            monkeypatch.setattr(
                module.taozhi_config,
                "get_settings",
                lambda: SimpleNamespace(
                    has_llm=False,
                    strong_model="",
                    context_evidence_budget_tokens=2500,
                    context_conversation_digest_tokens=600,
                    token_estimate_cjk_weight=1.0,
                    token_estimate_other_chars=3.5,
                ),
            )
    monkeypatch.setattr(retrieval, "build_hyde_vector", hyde)
    monkeypatch.setattr(
        retrieval,
        "get_conversation_memory",
        lambda: SimpleNamespace(
            get_followup_context=lambda *_, **kw: ([], []), load_digest=lambda *_: {}
        ),
    )
    monkeypatch.setattr(retrieval, "extract_search_keyword", lambda query: query)

    def run():
        """运行真实 RAG v4 编译图并收集状态更新。"""
        graph = workflow.build_rag_workflow(InMemorySaver())
        config = {"configurable": {"thread_id": "job:1"}}
        updates = list(
            graph.stream({"job_id": "job", "run_version": 1}, config, stream_mode="updates")
        )
        return {
            name: change for event in updates for name, change in event.items()
        }, graph.get_state(config).values

    return SimpleNamespace(
        job=job,
        search=search,
        search_multi=search_multi,
        hyde=hyde,
        model=model,
        config=cfg,
        data=data,
        run=run,
    )


def test_sufficient_evidence_skips_retry_and_handles_missing_model(rag):
    """验证证据充分时跳过补查，并在模型未配置时如实标注缺失。"""
    updates, state = rag.run()
    assert list(updates) == [
        "plan_query",
        "retrieve_evidence",
        "generate_answer",
        "verify_and_finalize",
    ]
    assert [change["phase"] for change in updates.values()] == [
        "query_planned",
        "evidence_ready",
        "answer_generated",
        "answer_finalized",
    ]
    assert state["retrieval_search_count"] == 1
    assert state["retrieval_decision"] == "generate_answer" and not state["hard_block"]
    assert _build_question_result(state)["model_calls"] == 0 and "尚未配置" in state["missing"][0]
    rag.hyde.assert_not_called()


@pytest.mark.parametrize(
    "question,allow,basis",
    [
        ("什么是 USB PD？", True, "public_reference"),
        ("什么是 USB PD？", False, "insufficient_evidence"),
        ("什么是 USB PD，本店这款能保证快充吗？", True, "insufficient_evidence"),
        ("帮我上网看看本店保修多久？", True, "insufficient_evidence"),
    ],
)
def test_empty_knowledge_base_keeps_public_definitions_separate(rag, question, allow, basis):
    """验证空知识库下公开定义与内部结论分离，硬阻断状态正确。"""
    rag.job.update(
        question=question, payload={"allow_public_reference": allow, "require_review": True}
    )
    rag.search.return_value = []
    updates, state = rag.run()
    result = _build_question_result(state)
    assert "generate_answer" not in updates and result["answer_basis"] == basis
    assert result["guidance"] and not result["citations"]
    assert bool(result["public_sources"]) == (basis == "public_reference")
    assert state["review"] == (basis == "public_reference")
    assert state["hard_block"] == (basis == "insufficient_evidence")


def test_manual_excerpt_retains_late_eligibility_conditions(rag):
    """验证禁外发人工原文摘录保留后置的适用条件。"""
    rag.job.update(question="保修条件是什么？", payload={"allow_external": False})
    text = "保修规定。" + "请核对购买凭证。" * 72 + "仅限直营渠道，第三方店铺除外。"
    rag.search.return_value = [_document(quote=text)]
    _, state = rag.run()
    assert state["answer_basis"] == "source_excerpt" and text in state["answer"]


@pytest.mark.parametrize(
    "adaptive,score,rerank,reason",
    [
        (True, 0.1, 0.2, "retry_low_confidence"),
        (False, 0.01, 0.9, "retry_weak_evidence"),
    ],
)
def test_retry_merges_new_evidence_and_accounts_for_hyde_once(
    rag, monkeypatch, adaptive, score, rerank, reason
):
    """验证低置信补查合并新证据，且 HyDE 只计一次用量。"""
    rag.config.adaptive_hyde = adaptive
    first = _document(score=score, rerank_score=rerank)
    hits = [[first], [first, _document("supplement")]]

    def search(*_, trace_out, **kwargs):
        """替身检索函数，返回预设命中并写入检索计时。"""
        trace_out.update(embed_ms=3, pg_ann_ms=4, hyde_ann_ms=1, es_fallback=True)
        return hits.pop(0)

    def hyde(*_, trace_out, **kwargs):
        """替身 HyDE 函数，写入改写耗时与 token 用量。"""
        trace_out.update(elapsed_ms=4, used=True, llm_attempts=1, total_tokens=11)
        return object()

    rag.search.side_effect = search
    rag.hyde.side_effect = hyde
    monkeypatch.setattr(retrieval, "extract_search_keyword", lambda query: "新词")
    updates, state = rag.run()
    assert updates["retrieve_evidence"]["retrieval_retry_reason"] == reason
    assert state["retrieval_search_count"] == 2
    assert [change["phase"] for change in updates.values()] == [
        "query_planned",
        "evidence_ready",
        "answer_generated",
        "answer_finalized",
    ]
    assert [doc["chunk_id"] for doc in state["evidence"]] == ["primary", "supplement"]
    assert state["timing"]["embed_ms"] == 6 and state["timing"]["pg_ann_ms"] == 10
    assert state["timing"]["hyde_ms"] == 4 and state["token_usage"]["total_tokens"] == 11
    assert state["degraded"]["es_fallback"] and state["degraded"]["adaptive_retry"]
    assert (rag.search.call_args_list[0].kwargs["hyde_vector"] is None) == adaptive
    assert (rag.search.call_args_list[1].kwargs["hyde_vector"] is not None) == adaptive
    rag.hyde.assert_called_once()


def test_missing_entity_triggers_targeted_crag_retry(rag):
    """验证多实体比较提问首轮仅命中单一实体时触发定向补充检索。"""
    rag.job.update(question="对比 MC-500 和 MC-501 的切幅")
    hit_500 = _document("d500", quote="MC-500 切幅为 120mm。", score=0.2, rerank_score=0.95)
    hit_501 = _document("d501", quote="MC-501 切幅为 220mm。", score=0.18, rerank_score=0.92)
    rag.search.side_effect = [[hit_500], [hit_501]]
    updates, state = rag.run()
    assert updates["retrieve_evidence"]["retrieval_retry_reason"] == "retry_missing_entity"
    assert state["retrieval_search_count"] == 2
    assert {doc["chunk_id"] for doc in state["evidence"]} == {"d500", "d501"}
    assert "MC-501" in rag.search.call_args_list[1].args[2]


@pytest.mark.parametrize(
    "has_evidence,allow_external,question,reason,hard,review",
    [
        (False, True, "商品背板颜色是什么？", "no_authorized_evidence", True, False),
        (False, False, "商品背板颜色是什么？", "no_authorized_evidence", True, False),
        (True, False, "商品背板颜色是什么？", "external_processing_blocked", False, True),
        (True, False, "本月毛利和结算账期怎么算？", "no_finance_evidence", True, False),
        (True, True, "本月毛利和结算账期怎么算？", "no_finance_evidence", True, False),
    ],
)
def test_no_model_routes_keep_review_and_publish_contract(
    rag, has_evidence, allow_external, question, reason, hard, review
):
    """验证无模型或门禁拦截路由仍保持复核、硬阻断与财务依据契约。"""
    rag.job["question"] = question
    rag.job["payload"].update(allow_external=allow_external, require_review=True)
    rag.search.return_value = [_document(quote="商品背板颜色为黑色。")] if has_evidence else []
    updates, state = rag.run()
    result = _build_question_result(state)
    assert "generate_answer" not in updates
    assert result["hard_block"] == hard and state["review"] == review and result["model_calls"] == 0
    assert state["retrieval_decision"] == reason and result["missing"]
    if hard:
        assert "没有足够的授权资料" in result["answer"]
    else:
        assert state["evidence"][0]["quote"] in result["answer"] and "人工核验" in result["answer"]
    if not has_evidence:
        assert state["retrieval_search_count"] == 1
        rag.search.assert_called_once()


@pytest.mark.parametrize("allow_external", [True, False])
def test_model_free_graph_shows_only_applicable_manual_excerpts(rag, allow_external):
    """验证无模型图只展示适用的人工原文摘录并正确引用。"""
    rag.job.update(
        question="MC-500 的切幅是多少？",
        payload={"allow_external": allow_external, "require_review": True},
    )
    rag.search.return_value = [
        _document("other-model", quote="MC-501 切幅为 220mm。"),
        _document("right-model", quote="MC-500 切幅为 120mm，仅适用于合成批次。"),
    ]
    updates, state = rag.run()
    result = _build_question_result(state)
    assert ("generate_answer" in updates) == allow_external
    assert (
        state["review"]
        and result["answer_basis"] == "source_excerpt"
        and not result["public_sources"]
    )
    assert result["model_calls"] == 0 and not result["cache_hit"]
    assert [citation["cited"] for citation in result["citations"]] == [False, True]
    assert (
        state["evidence"][1]["quote"] + " [2]" in result["answer"]
        and "220mm" not in result["answer"]
    )


@pytest.mark.parametrize("allow_external,input_level", [(False, 1), (True, 3)])
def test_followup_pins_previous_question_and_keeps_its_external_policy(
    rag, monkeypatch, allow_external, input_level
):
    """验证追问锁定上一问并沿用其外部处理策略。"""
    rag.job["question"] = "它的规格呢"
    previous = {
        "id": "prior",
        "question": "合成内部提问",
        "allow_external": allow_external,
        "input_level": input_level,
    }
    references = Mock(return_value=previous)
    monkeypatch.setattr(rag.data, "conversation_question_reference", references)
    rag.search.return_value = []
    _, state = rag.run()
    assert (
        references.call_args_list[0].args[-1] is None
        and references.call_args_list[1].args[-1] == "prior"
    )
    assert state["prior_question_id"] == "prior" and previous["question"] not in repr(state)
    assert previous["question"] in rag.search.call_args_list[0].args[2]
    rag.hyde.assert_not_called()


def test_retained_conversation_source_checks_external_permission(rag, monkeypatch):
    """验证沿用会话来源前重新校验外部处理权限。"""
    previous = {"kind": "metric", "metric_id": "internal", "tenant_id": "tenant"}
    monkeypatch.setattr(
        retrieval,
        "get_conversation_memory",
        lambda: SimpleNamespace(
            get_followup_context=lambda *_, **kw: ([], [previous]), load_digest=lambda *_: {}
        ),
    )
    check = Mock(return_value=False)
    monkeypatch.setattr(rag.data, "sources_valid", check)
    updates, state = rag.run()
    assert (
        state["retrieval_decision"] == "external_processing_blocked"
        and "generate_answer" not in updates
    )
    assert previous in state["sources"] and check.call_args.args[2] == [previous]
    assert check.call_args.kwargs == {"external": True}


def test_postgres_previous_question_respects_owner_tenant_conversation_and_order(monkeypatch):
    """实际 PostgreSQL 排除跨范围、尚未完成及晚于本轮的提问，并支持根任务 ID 锚定会话。"""
    before = (datetime(2026, 1, 2, tzinfo=timezone.utc), "current")
    with database_connection() as conn:
        conn.execute(
            "CREATE TEMP TABLE jobs(id text,tenant_id text,owner_id text,conversation_id text,created_at timestamptz,"
            "kind text,state text,question text,input_level int,payload jsonb,result jsonb,sources jsonb) ON COMMIT DROP"
        )
        for identifier, tenant, owner, conversation, time, status in (
            ("older", "t", "u", "c", "2026-01-01", "completed"),
            ("before", "t", "u", "c", "2026-01-02", "completed"),
            ("later", "t", "u", "c", "2026-01-02", "completed"),
            ("future", "t", "u", "c", "2026-01-03", "completed"),
            ("wrong_tenant", "other", "u", "c", "2026-01-01", "completed"),
            ("wrong_owner", "t", "other", "c", "2026-01-01", "completed"),
            ("wrong_conversation", "t", "u", "other", "2026-01-01", "completed"),
            ("unfinished", "t", "u", "c", "2026-01-01", "running"),
        ):
            created = datetime.fromisoformat(time).replace(tzinfo=timezone.utc)
            conn.execute(
                "INSERT INTO jobs VALUES(%s,%s,%s,%s,%s,'ask',%s,'合成问题',2,'{\"allow_external\":false}',"
                "jsonb_build_object('citations',jsonb_build_array(jsonb_build_object('chunk_id',%s::text,'cited',true),"
                "jsonb_build_object('chunk_id','candidate','cited',false),jsonb_build_object('chunk_id','unmarked'))),'[]')",
                (identifier, tenant, owner, conversation, created, status, identifier),
            )
        row = conversation_question_reference(conn, "t", "u", "c", before)
        assert row["id"] == "before" and row["allow_external"] is False
        assert (
            conversation_question_reference(conn, "t", "u", "c", before, "older")["id"] == "older"
        )
        for reference in (
            "later",
            "future",
            "wrong_tenant",
            "wrong_owner",
            "wrong_conversation",
            "unfinished",
        ):
            assert conversation_question_reference(conn, "t", "u", "c", before, reference) is None

        current_principal = SimpleNamespace(id="u", tenant_id="t", boss=False, superuser=False)

        def fetch_chunk(_conn, _sql, params):
            """替身切片读取函数，返回合成切片内容。"""
            chunk_id = params[1]
            return {**_document(chunk_id), "id": chunk_id, "text": "合成资料", "node_id": "team"}

        monkeypatch.setattr(memory_service, "fetch_one", fetch_chunk)
        recalled, _ = memory_service.get_followup_context(
            conn, current_principal, "它的规格呢", 2, "c", before=before
        )
        assert [doc["chunk_id"] for doc in recalled] == ["before"]
