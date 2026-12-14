"""会话摘要：合并、结论映射与持久化适配契约。"""

from __future__ import annotations

from types import SimpleNamespace

from psycopg.types.json import Jsonb

from taozhi.application.memory.recall import digest_claims, render_digest
from taozhi.infrastructure.memory import interfaces
from taozhi.infrastructure.persistence import conversation_digest_repo


class _Result:
    """最小游标替身。"""

    def __init__(self, row):
        self._row = row

    def fetchone(self):
        """返回预置首行。"""
        return self._row


class _Conn:
    """记录 SQL 与参数的连接替身。"""

    def __init__(self, row=None):
        self.row = row
        self.calls: list[tuple[str, tuple]] = []

    def execute(self, sql, params=()):
        """记录一次执行并返回预置行。"""
        self.calls.append((sql, params))
        return _Result(self.row)


def test_load_returns_none_when_absent_and_dict_when_present():
    """无记录返回 None，有记录返回摘要字典。"""
    assert (
        conversation_digest_repo.load(_Conn(), tenant_id="t", owner_id="u", conversation_id="c")
        is None
    )
    conn = _Conn({"digest": {"established": [{"text": "结论"}]}})
    loaded = conversation_digest_repo.load(conn, tenant_id="t", owner_id="u", conversation_id="c")
    assert loaded["established"][0]["text"] == "结论"


def test_upsert_writes_jsonb_and_covered_job_ids():
    """写入语句携带 jsonb 摘要与已覆盖任务编号。"""
    conn = _Conn()
    conversation_digest_repo.upsert(
        conn,
        tenant_id="t",
        owner_id="u",
        conversation_id="c",
        digest={"established": []},
        covered_job_ids=["job_1"],
    )
    sql, params = conn.calls[0]
    assert "conversation_digests" in sql and "ON CONFLICT" in sql
    assert isinstance(params[3], Jsonb)
    assert params[4] == ["job_1"]


def test_adapter_delegates_digest_calls(monkeypatch):
    """记忆适配器把读写委托给会话摘要仓储，并按主体限定租户。"""
    seen: dict = {}

    def fake_load(conn, **kwargs):
        """记录读取参数。"""
        seen.update(kwargs)
        return {"established": []}

    def fake_upsert(conn, **kwargs):
        """记录写入参数。"""
        seen.update(kwargs)

    monkeypatch.setattr(interfaces.conversation_digest_repo, "load", fake_load)
    monkeypatch.setattr(interfaces.conversation_digest_repo, "upsert", fake_upsert)
    adapter = interfaces.MemoryAdapter()
    principal = SimpleNamespace(tenant_id="tenant_a", id="user_1")
    adapter.load_digest(object(), principal, "conv_1")
    assert seen["tenant_id"] == "tenant_a" and seen["owner_id"] == "user_1"
    adapter.save_digest(object(), principal, "conv_1", {"established": []}, ["job_1"])
    assert seen["covered_job_ids"] == ["job_1"]


def test_digest_claims_map_evidence_index_to_document_id():
    """专家结论按证据下标映射到文档编号。"""
    findings = [
        {"claim": "价格 12 元", "evidence_index": 0},
        {"claim": "MOQ 500 件", "evidence_index": 5},
    ]
    evidence = [{"document_id": "DOC_1"}]
    claims = digest_claims(findings, evidence)
    assert claims[0] == {"text": "价格 12 元", "evidence": ["DOC_1"]}
    assert claims[1] == {"text": "MOQ 500 件", "evidence": []}


def test_render_digest_marks_non_evidence_block():
    """摘要渲染保留来源编号，超出预算时标注截断。"""
    digest = {"established": [{"text": "价格 12 元", "evidence": ["DOC_1"]}]}
    rendered = render_digest(digest, max_chars=1000)
    assert "价格 12 元" in rendered and "DOC_1" in rendered
    assert "会话摘要已按预算截断" in render_digest(digest, max_chars=5)
