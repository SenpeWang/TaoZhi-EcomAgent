"""上下文压缩：确定性摘要、预算与回退契约。"""
from __future__ import annotations

from taozhi.application.memory.compression import (
    compact_evidence,
    compact_observations,
    needs_summary,
)
from taozhi.domain.context_budget import TokenProfile

PROFILE = TokenProfile(cjk_weight=1.0, other_chars_per_token=4.0)


def _evidence() -> list[dict]:
    """构造五条带关键指标的证据。"""
    return [
        {
            "evidence_id": f"e{index}",
            "role": "市场情报",
            "channel": "web",
            "status": "ok",
            "summary": f"第{index}条证据摘要" * 4,
            "key_metrics": [f"价格{index}元"],
        }
        for index in range(1, 6)
    ]


def test_compact_evidence_keeps_recent_and_marks_dropped_ids():
    """最近若干条保留原文，较早条目进入带证据编号的摘要。"""
    result = compact_evidence(_evidence(), budget_tokens=2000, keep_recent=2,
                              excerpt_chars=50, profile=PROFILE)
    assert [item["evidence_id"] for item in result.kept] == ["e4", "e5"]
    assert result.dropped_ids == ["e1", "e2", "e3"]
    assert "e1" in result.summary and "价格1元" in result.summary
    assert result.tokens_after < result.tokens_before
    assert result.used_model is False


def test_compact_evidence_uses_summarizer_only_when_over_budget():
    """超出预算且有摘要器时才调用模型，并标记使用模型。"""
    result = compact_evidence(_evidence(), budget_tokens=50, keep_recent=1,
                              excerpt_chars=50, profile=PROFILE,
                              summarizer=lambda payload: "压缩摘要")
    assert result.used_model is True
    assert "压缩摘要" in result.summary


def test_compact_evidence_falls_back_when_summarizer_fails():
    """摘要器异常时保留确定性结果，不向调用方抛错。"""
    def boom(payload: str) -> str:
        """模拟模型摘要失败。"""
        raise RuntimeError("model down")

    result = compact_evidence(_evidence(), budget_tokens=50, keep_recent=1,
                              excerpt_chars=50, profile=PROFILE, summarizer=boom)
    assert result.used_model is False
    assert "e1" in result.summary


def test_compact_observations_keeps_recent_steps_and_names_tools():
    """较早观测压成单行摘要，最近一步保留原文。"""
    observations = [
        {"step": index, "tool": "search_web", "status": "ok", "data_count": index,
         "parameters": {"query": f"查询{index}"}, "preview": f"预览{index}"}
        for index in range(1, 4)
    ]
    result = compact_observations(observations, budget_tokens=2000, keep_recent=1,
                                  preview_chars=20, profile=PROFILE)
    assert [item["step"] for item in result.kept] == [3]
    assert result.dropped_ids == ["step_1", "step_2"]
    assert "search_web" in result.summary and "查询1" in result.summary


def test_needs_summary_compares_against_budget():
    """压缩后仍超预算时返回真。"""
    result = compact_evidence(_evidence(), budget_tokens=2000, keep_recent=1,
                              excerpt_chars=50, profile=PROFILE)
    assert needs_summary(result, budget_tokens=0) is True
    assert needs_summary(result, budget_tokens=2000) is False
