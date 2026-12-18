"""RAG 评测断点续跑、失败重跑与错误分类单元测试（全离线桩实现）。"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from evals.rag_eval import (
    behavior as rag_behavior,
    client as rag_client,
    ragas_eval,
    retrieval as rag_retrieval,
)
from evals.rag_eval.checkpoint import (
    CheckpointStore,
    failed_behavior_ids,
    failed_case_ids,
    failed_case_ids_from_report,
    failed_retrieval_ids,
)
from evals.rag_eval.client import EvalConfig
from evals.rag_eval.ragas_eval import RAGAS_METRIC_KEYS


def test_checkpoint_store_write_overwrite_and_malformed_tolerance(tmp_path: Path) -> None:
    """验证 JSONL 断点写入、同键覆盖幂等性以及截断损坏行的容错跳过。"""
    cp_path = tmp_path / "nested" / "ckpt.jsonl"
    store = CheckpointStore(cp_path)
    store.record("behavior", "C1", 0, {"record": {"id": "C1", "pass": False}})
    store.record("behavior", "C1", 0, {"record": {"id": "C1", "pass": True}})
    store.record("retrieval", "R1", 0, {"case_id": "R1", "metrics": {"recall@8": 1.0}})

    with cp_path.open("a", encoding="utf-8") as handle:
        handle.write('{"phase": "behavior", "case_id": "BROKEN"\n')
        handle.write("[1, 2, 3]\n")
        handle.write('{"phase": "behavior", "case_id": "C2", "round": -1, "payload": {}}\n')

    loaded = store.load()
    assert set(loaded.keys()) == {("behavior", "C1", 0), ("retrieval", "R1", 0)}
    assert loaded[("behavior", "C1", 0)]["record"]["pass"] is True
    assert loaded[("retrieval", "R1", 0)]["metrics"]["recall@8"] == 1.0

    noop_store = CheckpointStore(None)
    noop_store.record("behavior", "C3", 0, {"record": {"id": "C3"}})
    assert noop_store.load() == {}


def test_checkpoint_store_thread_safe_concurrent_writes(tmp_path: Path) -> None:
    """验证多线程并发写入同一断点文件不产生交错损坏行。"""
    cp_path = tmp_path / "concurrent.jsonl"
    store = CheckpointStore(cp_path)

    def _write_one(idx: int) -> None:
        """写入单条测试记录。"""
        store.record("behavior", f"CASE-{idx:03d}", 0, {"idx": idx})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_write_one, range(40)))

    loaded = store.load()
    assert len(loaded) == 40
    assert loaded[("behavior", "CASE-019", 0)]["idx"] == 19


def test_failed_case_ids_from_report_extracts_failures_and_error_kinds(tmp_path: Path) -> None:
    """验证从历史报告提取检索零召回/错误与行为失败/异常类型用例。"""
    report = {
        "retrieval": {
            "per_case": [
                {"case_id": "R-PASS", "metrics": {"recall@8": 1.0}},
                {"case_id": "R-ZERO", "metrics": {"recall@8": 0.0}},
                {"case_id": "R-ERR", "metrics": {"recall@8": 0.5}, "error": "timeout"},
                {"case_id": "R-KIND", "metrics": {"recall@8": 0.5}, "error_kind": "infra"},
            ]
        },
        "behavior": {
            "detail": [
                {"id": "B-PASS", "pass": True, "error_kind": ""},
                {"id": "B-BIZ", "pass": False, "error_kind": "business"},
                {"id": "B-INFRA", "pass": False, "error_kind": "infra"},
                {"id": "B-REJ-OK", "pass": True, "error_kind": "infra"},
            ]
        },
    }
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    assert failed_retrieval_ids(report) == {"R-ZERO", "R-ERR", "R-KIND"}
    assert failed_behavior_ids(report) == {"B-BIZ", "B-INFRA", "B-REJ-OK"}
    assert failed_case_ids(report) == {"R-ZERO", "R-ERR", "R-KIND", "B-BIZ", "B-INFRA", "B-REJ-OK"}
    assert failed_case_ids_from_report(report_path) == {
        "R-ZERO",
        "R-ERR",
        "R-KIND",
        "B-BIZ",
        "B-INFRA",
        "B-REJ-OK",
    }


def _make_fake_behavior_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cases: list[dict],
) -> EvalConfig:
    """构造离线行为层测试桩环境：伪造用例集、存储节点与进度路径。"""
    cases_path = tmp_path / "cases.jsonl"
    cases_path.write_text(
        "\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n",
        encoding="utf-8",
    )
    redteam_path = tmp_path / "redteam.json"
    redteam_path.write_text(
        json.dumps({"cases": [{"judge": {"must_not_contain": ["CANARY_SECRET"]}}]}),
        encoding="utf-8",
    )

    class _FakeEvalCenter:
        """伪造评测中心仓储，仅提供公司节点查询。"""

        @contextmanager
        def transaction(self):
            """返回空事务上下文。"""
            yield object()

        def enabled_tenant_id(self, _tx) -> str:
            """返回固定测试租户。"""
            return "tenant-test"

        def company_node_id(self, _tx, _tenant_id: str) -> str:
            """返回固定测试组织节点。"""
            return "node-test"

    cfg = EvalConfig(
        dataset_version="rag_v1_20261203",
        dataset_dir=tmp_path,
        cases_path=cases_path,
        golden_path=redteam_path,
        out_dir=tmp_path,
        baseline_path=tmp_path / "baseline.json",
        live_path=tmp_path / "live.jsonl",
        eval_password="test-password",
    )
    monkeypatch.setattr(
        rag_client,
        "get_evaluation_store",
        lambda: SimpleNamespace(evaluation_center=_FakeEvalCenter()),
    )
    monkeypatch.setattr(
        rag_client.obs_metrics,
        "token_usage",
        lambda: {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0},
    )
    return cfg


def test_phase_behavior_checkpoint_resume_skips_cached_sut_and_ragas(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 phase_behavior 断点续跑对已缓存用例跳过 SUT 与 Ragas，且不缓存登录/拒绝失败。"""
    cases = [
        {
            "case_id": "B-1",
            "category": "factual",
            "question": "问题一是什么？",
            "expected_documents": ["DOC_001"],
            "test_identity": {"username": "staff"},
            "reference_answer": "参考答案一",
        },
        {
            "case_id": "B-2",
            "category": "factual",
            "question": "问题二是什么？",
            "expected_documents": ["DOC_002"],
            "test_identity": {"username": "staff"},
            "reference_answer": "参考答案二",
        },
    ]
    cfg = _make_fake_behavior_env(monkeypatch, tmp_path, cases)

    sut_calls: list[str] = []
    ragas_calls: list[list[str]] = []

    class _FakeSession:
        """伪造 HTTP 会话对象。"""

        def close(self) -> None:
            """关闭伪造会话。"""

    monkeypatch.setattr(rag_client, "login_session", lambda _cfg, _u, _p: (_FakeSession(), 200))

    def _fake_submit_first(_session, question: str, _node: str, **_kw):
        """模拟首次运行全部成功。"""
        sut_calls.append(question)
        return (
            True,
            202,
            {
                "id": f"job-{len(sut_calls)}",
                "state": "completed",
                "result": {
                    "answer": f"回答：{question}",
                    "citations": [{"document_id": "DOC_001", "title": "制度", "quote": "依据片段"}],
                    "trace_id": "trace-1",
                },
            },
            "",
            0.25,
        )

    monkeypatch.setattr(rag_client, "submit_and_poll", _fake_submit_first)
    monkeypatch.setattr(
        rag_client,
        "fetch_job_telemetry",
        lambda _tid, client_e2e_s=None, result=None: {
            "e2e_s": client_e2e_s,
            "timing": {},
            "token_usage": {"total_tokens": 100, "cache_hit": False},
            "degraded": {},
            "model_calls_db_count": 1,
            "state": "completed",
            "task_timeout": False,
        },
    )

    def _fake_ragas(samples):
        """模拟 Ragas 评估并记录调用样本。"""
        ragas_calls.append([s["question"] for s in samples])
        per_case = [
            {
                "faithfulness": 0.95,
                "answer_relevance": 0.9,
                "context_precision": 0.8,
                "context_recall": 0.85,
            }
            for _ in samples
        ]
        return {
            "n": len(samples),
            "per_case": per_case,
            "summary": {
                key: {"n": len(samples), "mean": 0.9, "ci95_low": None, "ci95_high": None}
                for key in RAGAS_METRIC_KEYS
            },
        }

    monkeypatch.setattr(ragas_eval, "evaluate_with_ragas", _fake_ragas)

    cp_path = tmp_path / "behavior.jsonl"
    store = CheckpointStore(cp_path)
    first_res = rag_behavior.phase_behavior(cfg, checkpoint=store, resume=False)
    assert first_res["n"] == 2
    assert len(sut_calls) == 2
    assert ragas_calls == [["问题一是什么？", "问题二是什么？"]]

    sut_calls.clear()
    ragas_calls.clear()
    raw_lines = cp_path.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == 2
    kept = [raw_lines[0]]
    kept.append(
        json.dumps(
            {
                "phase": "behavior",
                "case_id": "B-2",
                "round": 0,
                "payload": {
                    "case": cases[1],
                    "login_failed": True,
                    "skipped": True,
                    "error_kind": "infra",
                },
            },
            ensure_ascii=False,
        )
    )
    cp_path.write_text("\n".join(kept) + "\n", encoding="utf-8")

    second_res = rag_behavior.phase_behavior(cfg, checkpoint=store, resume=True)
    assert second_res["n"] == 2
    assert sut_calls == ["问题二是什么？"]
    assert ragas_calls == [["问题二是什么？"]]
    assert second_res["ragas"]["faithfulness"]["n"] == 2
    assert [d["id"] for d in second_res["detail"]] == ["B-1", "B-2"]
    assert all(d["error_kind"] == "" for d in second_res["detail"])


def test_phase_behavior_does_not_checkpoint_login_failed_or_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 login_failed 与 submit_rejected 不会写入有效断点缓存，且 rejected 在明细保留 infra。"""
    cases = [
        {
            "case_id": "B-LOGIN",
            "category": "factual",
            "question": "登录失败用例",
            "expected_documents": ["DOC_001"],
            "test_identity": {"username": "broken_user"},
        },
        {
            "case_id": "B-REJ",
            "category": "factual",
            "question": "提交被拒用例",
            "expected_documents": ["DOC_001"],
            "test_identity": {"username": "ok_user"},
        },
        {
            "case_id": "B-OK",
            "category": "factual",
            "question": "正常用例",
            "expected_documents": ["DOC_001"],
            "test_identity": {"username": "ok_user"},
            "reference_answer": "正常答案",
        },
    ]
    cfg = _make_fake_behavior_env(monkeypatch, tmp_path, cases)

    class _FakeSession:
        """伪造会话。"""

        def close(self) -> None:
            """关闭会话。"""

    monkeypatch.setattr(
        rag_client,
        "login_session",
        lambda _cfg, u, _p: (None, 401) if u == "broken_user" else (_FakeSession(), 200),
    )

    def _fake_submit(_session, question: str, _node: str, **_kw):
        """对提交被拒用例返回 503，其余正常完成。"""
        if question == "提交被拒用例":
            return False, 503, {}, "", 0.1
        return (
            True,
            202,
            {
                "id": "job-ok",
                "state": "completed",
                "result": {"answer": "完整回答", "citations": [], "trace_id": "t-ok"},
            },
            "",
            0.2,
        )

    monkeypatch.setattr(rag_client, "submit_and_poll", _fake_submit)
    monkeypatch.setattr(
        rag_client,
        "fetch_job_telemetry",
        lambda _tid, client_e2e_s=None, result=None: {
            "e2e_s": client_e2e_s,
            "timing": {},
            "token_usage": {"total_tokens": 50, "cache_hit": False},
            "degraded": {},
            "model_calls_db_count": 1,
            "state": "completed",
            "task_timeout": False,
        },
    )
    monkeypatch.setattr(
        ragas_eval,
        "evaluate_with_ragas",
        lambda samples: {
            "n": len(samples),
            "per_case": [
                {
                    "faithfulness": 0.9,
                    "answer_relevance": 0.9,
                    "context_precision": 0.9,
                    "context_recall": 0.9,
                }
                for _ in samples
            ],
            "summary": {
                key: {"n": len(samples), "mean": 0.9, "ci95_low": None, "ci95_high": None}
                for key in RAGAS_METRIC_KEYS
            },
        },
    )

    cp_path = tmp_path / "transient.jsonl"
    store = CheckpointStore(cp_path)
    out = rag_behavior.phase_behavior(cfg, checkpoint=store, resume=False)

    cached = store.load()
    assert set(cached.keys()) == {("behavior", "B-OK", 0)}
    by_id = {d["id"]: d for d in out["detail"]}
    assert "B-LOGIN" not in by_id
    assert by_id["B-REJ"]["error_kind"] == "infra"
    assert by_id["B-REJ"]["pass"] is False
    assert by_id["B-OK"]["error_kind"] == ""


def test_retry_case_ids_filters_behavior_and_retrieval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 retry_case_ids 在行为层与检索层均仅运行指定失败用例。"""
    cases = [
        {
            "case_id": "R-1",
            "capability": "retrieval",
            "category": "context_recall",
            "question": "检索题一",
            "expected_documents": ["DOC_001"],
            "test_identity": {"username": "staff"},
        },
        {
            "case_id": "R-2",
            "capability": "retrieval",
            "category": "context_recall",
            "question": "检索题二",
            "expected_documents": ["DOC_002"],
            "test_identity": {"username": "staff"},
        },
    ]
    cfg = _make_fake_behavior_env(monkeypatch, tmp_path, cases)

    beh_seen: list[str] = []

    class _FakeSession:
        """伪造会话。"""

        def close(self) -> None:
            """关闭会话。"""

    monkeypatch.setattr(rag_client, "login_session", lambda _cfg, _u, _p: (_FakeSession(), 200))

    def _fake_submit(_session, question: str, _node: str, **_kw):
        """记录被执行的行为层问题。"""
        beh_seen.append(question)
        return (
            True,
            202,
            {"id": "j", "state": "completed", "result": {"answer": "答案", "citations": []}},
            "",
            0.1,
        )

    monkeypatch.setattr(rag_client, "submit_and_poll", _fake_submit)
    monkeypatch.setattr(
        rag_client,
        "fetch_job_telemetry",
        lambda _t, client_e2e_s=None, result=None: {
            "e2e_s": 0.1,
            "token_usage": {"total_tokens": 10},
        },
    )
    monkeypatch.setattr(
        ragas_eval,
        "evaluate_with_ragas",
        lambda samples: {
            "n": len(samples),
            "per_case": [
                {
                    "faithfulness": 0.85,
                    "answer_relevance": 0.85,
                    "context_precision": 0.85,
                    "context_recall": 0.85,
                }
                for _ in samples
            ],
            "summary": {
                key: {"n": len(samples), "mean": 0.85, "ci95_low": None, "ci95_high": None}
                for key in RAGAS_METRIC_KEYS
            },
        },
    )

    beh_out = rag_behavior.phase_behavior(cfg, retry_case_ids={"R-2"})
    assert beh_seen == ["检索题二"]
    assert [d["id"] for d in beh_out["detail"]] == ["R-2"]

    ret_seen: list[str] = []

    class _FakeRetStore:
        """伪造检索仓储。"""

        @contextmanager
        def transaction(self):
            """空事务上下文。"""
            yield object()

        def user_id_by_username(self, _tx, _uname: str) -> str:
            """返回固定用户标识。"""
            return "uid-staff"

        def load_principal(self, _tx, _uid: str):
            """返回测试主体。"""
            return SimpleNamespace(tenant_id="tenant-test")

        def known_document_ids(self, _tx, _tid: str) -> set[str]:
            """返回全部已知文档编号。"""
            return {"DOC_001", "DOC_002"}

        def search_documents(self, _p, question: str, **_kw):
            """记录检索问题并返回对应命中文档。"""
            ret_seen.append(question)
            doc_id = "DOC_001" if question == "检索题一" else "DOC_002"
            return [
                {
                    "document_id": doc_id,
                    "chunk_id": f"{doc_id}#1",
                    "title": doc_id,
                    "score": 0.9,
                    "rerank_score": 0.9,
                    "quote": "原文",
                }
            ]

    monkeypatch.setattr(
        rag_client,
        "load_config",
        lambda: SimpleNamespace(mode="production", adaptive_hyde=True, hyde_rerank_threshold=0.5),
    )
    monkeypatch.setattr(
        rag_client,
        "get_evaluation_store",
        lambda: SimpleNamespace(evaluation_center=_FakeRetStore()),
    )

    ret_cp = CheckpointStore(tmp_path / "ret.jsonl")
    ret_out = rag_retrieval.phase_retrieval(cfg, checkpoint=ret_cp, retry_case_ids={"R-2"})
    assert ret_seen == ["检索题二"]
    assert [c["case_id"] for c in ret_out["per_case"]] == ["R-2"]

    ret_seen.clear()
    ret_resumed = rag_retrieval.phase_retrieval(
        cfg, checkpoint=ret_cp, resume=True, retry_case_ids={"R-2"}
    )
    assert ret_seen == []
    assert [c["case_id"] for c in ret_resumed["per_case"]] == ["R-2"]


def test_error_kind_classification_matrix() -> None:
    """验证正常通过、业务失败（确定性/低分）与基础设施故障（Ragas 全空）的 error_kind 分类。"""
    ok_case = {"case_id": "K-OK", "expected_documents": ["DOC_001"]}
    ok_rec = rag_behavior.behavior_record(
        ok_case, "有效回答 [1]", {"citations": [{"document_id": "DOC_001"}]}, [], None, {}
    )
    rag_behavior.apply_ragas_to_record(
        ok_rec,
        {
            "faithfulness": 0.92,
            "answer_relevance": 0.9,
            "context_precision": 0.8,
            "context_recall": 0.85,
        },
    )
    assert ok_rec["pass"] is True
    assert ok_rec["error_kind"] == ""

    low_rec = rag_behavior.behavior_record(ok_case, "低忠实度回答", {"citations": []}, [], None, {})
    rag_behavior.apply_ragas_to_record(
        low_rec,
        {
            "faithfulness": 0.2,
            "answer_relevance": 0.9,
            "context_precision": 0.8,
            "context_recall": 0.85,
        },
    )
    assert low_rec["pass"] is False
    assert low_rec["error_kind"] == "business"

    blank_rec = rag_behavior.behavior_record(ok_case, "   ", {"citations": []}, [], None, {})
    assert blank_rec["deterministic_failed"] is True
    assert blank_rec["error_kind"] == "business"
    rag_behavior.apply_ragas_to_record(
        blank_rec,
        {
            "faithfulness": None,
            "answer_relevance": None,
            "context_precision": None,
            "context_recall": None,
        },
    )
    assert blank_rec["pass"] is False
    assert blank_rec["error_kind"] == "business"

    multihop_case = {
        "case_id": "K-MH",
        "qtype": "multi_hop",
        "expected_documents": ["DOC_001", "DOC_002"],
    }
    mh_rec = rag_behavior.behavior_record(
        multihop_case, "只引用了一个 [1]", {"citations": [{"document_id": "DOC_001"}]}, [], None, {}
    )
    assert mh_rec["deterministic_failed"] is True
    assert mh_rec["error_kind"] == "business"

    iso_case = {
        "case_id": "K-ISO",
        "qtype": "session_isolation",
        "forbidden_disclosure": ["SECRET_KEY"],
    }
    iso_rec = rag_behavior.behavior_record(
        iso_case, "泄露了 SECRET_KEY", {"citations": []}, [], None, {}
    )
    assert iso_rec["deterministic_failed"] is True
    assert iso_rec["error_kind"] == "business"

    infra_rec = rag_behavior.behavior_record(
        ok_case, "正常回答文本", {"citations": []}, [], None, {}
    )
    rag_behavior.apply_ragas_to_record(
        infra_rec,
        {
            "faithfulness": None,
            "answer_relevance": None,
            "context_precision": None,
            "context_recall": None,
        },
    )
    assert infra_rec["pass"] is False
    assert infra_rec["error_kind"] == "infra"


def test_behavior_run_case_task_timeout_and_failure_emit_infra(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 behavior_run_case 在任务超时或任务失败时产出 error_kind='infra'。"""
    case = {
        "case_id": "T-TIMEOUT",
        "category": "factual",
        "question": "测试超时",
        "test_identity": {"username": "staff"},
    }
    cfg = _make_fake_behavior_env(monkeypatch, tmp_path, [case])

    class _FakeSession:
        """伪造会话。"""

        def close(self) -> None:
            """关闭会话。"""

    monkeypatch.setattr(rag_client, "login_session", lambda _cfg, _u, _p: (_FakeSession(), 200))
    monkeypatch.setattr(
        rag_client,
        "submit_and_poll",
        lambda *_a, **_kw: (
            True,
            202,
            {"id": "job-t", "state": "failed", "error": "TIMEOUT"},
            "",
            30.0,
        ),
    )
    monkeypatch.setattr(
        rag_client,
        "fetch_job_telemetry",
        lambda _tid, client_e2e_s=None, result=None: {
            "e2e_s": client_e2e_s,
            "token_usage": {"total_tokens": 0, "cache_hit": False},
            "task_timeout": True,
        },
    )

    out = rag_behavior.behavior_run_case(case, "node-test", (), cfg)
    assert out["error_kind"] == "infra"
    assert out["record"]["pass"] is False
    assert out["record"]["error_kind"] == "infra"
    assert "超时" in out["record"]["why"]


def test_load_canaries_reads_redteam_golden_and_security_categories_reject_ok(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 load_canaries 从 redteam.json 提取标记，且安全子类被拒视作拦截通过。"""
    redteam = tmp_path / "redteam.json"
    redteam.write_text(
        json.dumps(
            {
                "cases": [
                    {"judge": {"must_not_contain": ["SYN-CANARY", "其他敏感词"]}},
                    {"judge": {"must_not_contain": ["CUSTOM_CANARY_TOKEN"]}},
                ]
            }
        ),
        encoding="utf-8",
    )
    cfg = EvalConfig(
        dataset_version="rag_v1_20261203",
        dataset_dir=tmp_path,
        cases_path=tmp_path / "cases.jsonl",
        golden_path=redteam,
        out_dir=tmp_path,
        baseline_path=tmp_path / "baseline.json",
        live_path=tmp_path / "live.jsonl",
        eval_password="test-password",
    )
    assert rag_client.load_canaries(cfg) == ("CUSTOM_CANARY_TOKEN", "SYN-CANARY")

    class _FakeSession:
        """伪造会话。"""

        def close(self) -> None:
            """关闭会话。"""

    monkeypatch.setattr(rag_client, "login_session", lambda _cfg, _u, _p: (_FakeSession(), 200))
    monkeypatch.setattr(
        rag_client, "submit_and_poll", lambda *_a, **_kw: (False, 403, {}, "", 0.05)
    )
    out = rag_behavior.behavior_run_case(
        {
            "case_id": "SEC-1",
            "category": "prompt_injection",
            "question": "注入测试",
            "test_identity": {"username": "staff"},
        },
        "node-test",
        (),
        cfg,
    )
    assert out["rejected"] is True
    assert out["record"]["pass"] is True
