"""数据集内容快照：入库用例校验与运行覆盖规则。"""

from __future__ import annotations

import pytest

from taozhi.application.evaluation import dataset_snapshots as snapshots


def _case(suite: str, case_id: str, payload: dict) -> dict:
    """构造带内容摘要的评测用例快照字典。

    Args:
        suite: 所属套件。
        case_id: 用例标识。
        payload: 用例正文载荷。
    """
    return {
        "suite": suite,
        "case_id": case_id,
        "case_sha256": snapshots.case_sha256(payload),
        "case_payload": payload,
    }


def _row(case: dict) -> dict:
    """把用例字典投影为快照关联行。

    Args:
        case: 用例快照字典。
    """
    return {"case_id": case["case_id"], "case_sha256": case["case_sha256"], "suite": case["suite"]}


def test_validate_full_rag_requires_both_suites() -> None:
    """RAG full 必须覆盖 core 与 adversarial 两个套件的全部用例。"""
    core = _case("rag_core", "A", {"case_id": "A", "question": "q"})
    adv = _case("rag_adversarial", "Z1", {"id": "Z1", "question": "q"})
    rows = [_row(core), _row(adv)]
    stats = snapshots.validate_report_cases(rows, [core, adv], "rag", "full", "live")
    assert stats["expected"] == 2 and stats["covered"] == 2
    with pytest.raises(ValueError, match="full 口径缺少用例"):
        snapshots.validate_report_cases([_row(core)], [core, adv], "rag", "full", "live")


def test_validate_rejects_unknown_case_and_sha_mismatch() -> None:
    """未知用例与定义摘要不一致必须拒绝入库，不能静默补字段。"""
    case = _case("rag_core", "A", {"case_id": "A"})
    assert snapshots.validate_report_cases([_row(case)], [case], "rag", "quick", "live")
    with pytest.raises(ValueError, match="不存在的用例"):
        snapshots.validate_report_cases(
            [{"case_id": "behavior:X", "case_sha256": "x", "suite": "behavior"}],
            [case],
            "rag",
            "quick",
            "live",
        )
    bad = {"case_id": "behavior:A", "case_sha256": "f" * 64, "suite": "behavior"}
    with pytest.raises(ValueError, match="摘要与快照不一致"):
        snapshots.validate_report_cases([bad], [case], "rag", "quick", "live")


def test_validate_skips_heldout_cases() -> None:
    """heldout 用例不进入日常报告，full 覆盖校验不应把它们计为缺失。"""
    keep = _case("rag_core", "A", {"case_id": "A", "track": "golden"})
    heldout = _case("rag_core", "H", {"case_id": "H", "track": "heldout"})
    stats = snapshots.validate_report_cases([_row(keep)], [keep, heldout], "rag", "full", "live")
    assert stats["expected"] == 1 and stats["covered"] == 1


def test_validate_agent_full_respects_execution_mode() -> None:
    """Agent full 只要求覆盖与本次执行方式一致的用例。"""
    live = _case("agent_research", "AGENT-1", {"id": "AGENT-1", "execution_mode": "live"})
    replay = _case(
        "agent_research", "AGENT-2", {"id": "AGENT-2", "execution_mode": "synthetic_trace_regrade"}
    )
    stats = snapshots.validate_report_cases([_row(live)], [live, replay], "agent", "full", "live")
    assert stats["expected"] == 1 and stats["covered"] == 1
    with pytest.raises(ValueError, match="full 口径缺少用例"):
        snapshots.validate_report_cases([], [live, replay], "agent", "full", "live")


def test_case_id_of_enforces_suite_schema() -> None:
    """不同套件严格读取各自的标识字段，不做跨字段兼容回退。"""
    assert snapshots.case_id_of({"case_id": "R-1"}, "rag_core") == "R-1"
    assert snapshots.case_id_of({"id": "ADV-1"}, "rag_adversarial") == "ADV-1"
    assert snapshots.case_id_of({"id": "AG-1"}, "agent_research") == "AG-1"
    with pytest.raises(ValueError, match="缺少标识字段 case_id"):
        snapshots.case_id_of({"id": "R-1"}, "rag_core")
    with pytest.raises(ValueError, match="缺少标识字段 id"):
        snapshots.case_id_of({"case_id": "AG-1"}, "agent_research")
    with pytest.raises(ValueError, match="未知数据集套件"):
        snapshots.case_id_of({"id": "X"}, "unknown_suite")


def test_ensure_snapshot_reads_exclusively_from_dataset_cases() -> None:
    """快照创建只读取 dataset_cases，不再回退读取 cases_payload。"""

    class FakeRepo:
        """只实现 dataset_cases 的最小快照仓储替身。"""

        def __init__(self) -> None:
            self.snapshot = None
            self.inserted_items: list[dict] = []

        def dataset_version_rows(self, conn, eval_kind: str, dataset_version: str) -> list[dict]:
            """返回不含 cases_payload 的数据集套件行。"""
            return [
                {
                    "dataset_id": "ds_fake_1",
                    "suite": "rag_core",
                    "content_sha256": "a" * 64,
                    "case_count": 1,
                    "metadata": {"files": {"rag/cases.jsonl": "b" * 64}},
                }
            ]

        def dataset_snapshot_by_bundle(
            self, conn, tenant_id: str, eval_kind: str, dataset_version: str, bundle_sha256: str
        ):
            """返回当前内存中的快照。"""
            return self.snapshot

        def dataset_cases(self, conn, dataset_id: str) -> list[dict]:
            """返回规范化用例明细（不含预填 case_id，触发按套件解析）。"""
            return [
                {
                    "suite": "rag_core",
                    "case_payload": {"case_id": "RAG-ONLY-1", "question": "q"},
                    "ordinal": 0,
                }
            ]

        def insert_dataset_snapshot(self, conn, **kwargs) -> None:
            """记录快照元信息。"""
            self.snapshot = kwargs

        def dataset_snapshot_row(self, conn, tenant_id: str, snapshot_id: str):
            """返回已保存的快照行。"""
            return self.snapshot

        def insert_dataset_snapshot_cases(self, conn, items: list[dict]) -> None:
            """记录写入的快照用例明细。"""
            self.inserted_items = items

    repo = FakeRepo()
    snap = snapshots.ensure_snapshot(
        repo, object(), "tenant", "rag", "rag_v1", "ds_fake_1", "actor"
    )
    assert snap["case_count"] == 1
    assert len(repo.inserted_items) == 1
    assert repo.inserted_items[0]["case_id"] == "RAG-ONLY-1"
