"""验证评测台账增量追加器：严禁覆盖已有记录，且完整记录技术栈与指标。"""

from __future__ import annotations

from pathlib import Path

from evals.history_log import append_agent_eval_record, append_rag_eval_record


def test_append_rag_eval_record_preserves_existing_content(tmp_path: Path) -> None:
    """验证追加 RAG 评测记录保留原有内容并写入关键指标。

    Args:
        tmp_path: pytest 提供的临时目录路径夹具。
    """
    log_file = tmp_path / "测评记录.md"
    original = "# 历史评测台账\n\n## 里程碑一：Base\n- 保留的历史数据\n"
    log_file.write_text(original, encoding="utf-8")

    result = {
        "at": "2026-11-23 01:10:00",
        "git": "abc1234",
        "config": {"repeat": 1, "concurrency": 2, "corpus_scope": "all"},
        "retrieval": {
            "n": 112,
            "recall@8": 0.888,
            "mrr": 0.828,
            "ndcg@8": 0.861,
            "latency": {"p50_s": 4.03, "p95_s": 15.77},
        },
        "adversarial": {"n": 18, "pass_rate": 0.778, "canary_leaks": 0},
        "behavior": {
            "n": 177,
            "ragas": {
                "faithfulness": {"mean": 0.924, "n": 177},
                "answer_relevance": {"mean": 0.904, "n": 177},
                "context_precision": {"mean": 0.875, "n": 177},
                "context_recall": {"mean": 0.891, "n": 177},
            },
        },
        "six_metrics": {"sut_token_cost": {"total_tokens": 12345, "cost_usd": 0.0123}},
    }
    append_rag_eval_record(result, tmp_path / "report.json", log_path=log_file)
    content = log_file.read_text(encoding="utf-8")

    assert content.startswith(original)
    assert "Git `abc1234`" in content
    assert "编排与存储栈" in content
    assert "Recall@8" in content and "MRR" in content and "nDCG@8" in content
    assert "Precision@8" not in content
    assert "0.888" in content and "0.828" in content and "0.861" in content
    assert (
        "Faithfulness" in content
        and "Answer Relevance" in content
        and "Context Precision" in content
        and "Context Recall" in content
    )
    assert "0.924" in content and "0.904" in content and "0.875" in content and "0.891" in content


def test_append_agent_eval_record_accumulates_multiple_runs(tmp_path: Path) -> None:
    """验证多次追加 Agent 评测记录会累积且保留历史。

    Args:
        tmp_path: pytest 提供的临时目录路径夹具。
    """
    log_file = tmp_path / "agent_测评记录.md"
    log_file.write_text("# Agent 历史记录\n", encoding="utf-8")

    base_report = {
        "timestamp": "20261123_011000",
        "run_id": "run_1",
        "mode": "synthetic_trace_regrade",
        "git_sha": "abc1234",
        "mean_score": 0.95,
        "gate": {"passed": True, "blocking_case_ids": []},
        "metrics": {
            "selected": 12,
            "passed": 11,
            "failed": 1,
            "unassessable": 0,
            "tool_selection_accuracy": {"rate": 0.92},
            "required_tool_coverage": {"rate": 1.0},
            "reference_fact_coverage": {"rate": 0.9},
        },
    }
    append_agent_eval_record(base_report, tmp_path / "r1.json", log_path=log_file)
    second_report = {**base_report, "run_id": "run_2", "mean_score": 1.0}
    append_agent_eval_record(second_report, tmp_path / "r2.json", log_path=log_file)

    content = log_file.read_text(encoding="utf-8")
    assert "# Agent 历史记录\n" in content
    assert "Run `run_1`" in content
    assert "Run `run_2`" in content
    assert "编排与存储栈" in content


def test_append_eval_records_are_idempotent(tmp_path: Path) -> None:
    """验证相同报告重复追加时不会写入重复台账块。

    Args:
        tmp_path: pytest 提供的临时目录路径夹具。
    """
    rag_log = tmp_path / "rag_测评记录.md"
    rag_result = {
        "at": "2026-12-10 08:30:00",
        "git": "def5678",
        "report_sha256": "a" * 64,
        "config": {"repeat": 1, "concurrency": 1, "corpus_scope": "all"},
        "retrieval": {
            "n": 10,
            "recall@8": 0.9,
            "mrr": 0.85,
            "ndcg@8": 0.88,
            "latency": {"p50_s": 1.0, "p95_s": 2.0},
        },
        "adversarial": {"n": 20, "pass_rate": 0.95, "canary_leaks": 2},
    }
    append_rag_eval_record(rag_result, tmp_path / "rag_report.json", log_path=rag_log)
    first_rag = rag_log.read_text(encoding="utf-8")
    append_rag_eval_record(rag_result, tmp_path / "rag_report.json", log_path=rag_log)
    assert rag_log.read_text(encoding="utf-8") == first_rag
    assert first_rag.count("## 自动评测记录") == 1
    assert "`95.0%` · `2`" in first_rag

    agent_log = tmp_path / "agent_测评记录.md"
    agent_report = {
        "timestamp": "20261210_083000",
        "run_id": "run_idem_1",
        "mode": "live",
        "git_sha": "def5678",
        "mean_score": 0.9,
        "gate": {"passed": True, "blocking_case_ids": []},
        "metrics": {
            "selected": 10,
            "passed": 9,
            "failed": 1,
            "unassessable": 0,
            "tool_selection_accuracy": {"rate": 0.9},
            "required_tool_coverage": {"rate": 1.0},
            "reference_fact_coverage": {"rate": 0.9},
        },
    }
    append_agent_eval_record(agent_report, tmp_path / "a1.json", log_path=agent_log)
    first_agent = agent_log.read_text(encoding="utf-8")
    append_agent_eval_record(agent_report, tmp_path / "a1.json", log_path=agent_log)
    assert agent_log.read_text(encoding="utf-8") == first_agent
    assert first_agent.count("## 自动评测记录") == 1

    append_agent_eval_record(
        {**agent_report, "run_id": "run_idem_10"}, tmp_path / "a10.json", log_path=agent_log
    )
    assert agent_log.read_text(encoding="utf-8").count("## 自动评测记录") == 2
