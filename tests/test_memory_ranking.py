"""长期记忆排序与会话摘要合并纯函数契约。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from taozhi.domain.memory import merge_digest, rank_facts

NOW = datetime(2026, 12, 7, tzinfo=timezone.utc)


def _fact(
    subject: str, predicate: str, obj: str, *, confidence: float = 0.9, days_ago: int = 0
) -> dict:
    """构造一条带更新时间的测试事实。"""
    stamp = (NOW - timedelta(days=days_ago)).isoformat()
    return {
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "confidence": confidence,
        "updated_at": stamp,
    }


def test_rank_facts_filters_by_confidence_and_keyword():
    """低于置信度阈值的事实被丢弃，查询词命中主体优先。"""
    facts = [
        _fact("保温杯", "出厂价", "12元", confidence=0.9),
        _fact("保温杯", "缺陷率", "2%", confidence=0.2),
        _fact("手机壳", "出厂价", "3元", confidence=0.9),
    ]
    ranked = rank_facts(
        facts, query="保温杯", now=NOW, half_life_days=30, min_confidence=0.5, limit=5
    )
    assert [item["predicate"] for item in ranked] == ["出厂价"]


def test_rank_facts_prefers_recent_and_dedupes_subject_predicate():
    """同主体同关系只保留一项，越新的更新时间得分越高。"""
    facts = [
        _fact("保温杯", "出厂价", "旧价", days_ago=180),
        _fact("保温杯", "出厂价", "新价", days_ago=0),
    ]
    ranked = rank_facts(
        facts, query="保温杯", now=NOW, half_life_days=30, min_confidence=0.5, limit=5
    )
    assert len(ranked) == 1
    assert ranked[0]["object"] == "新价"


def test_rank_facts_without_query_orders_by_confidence():
    """空查询时按置信度与时效排序，不做关键词过滤。"""
    facts = [
        _fact("保温杯", "出厂价", "12元", confidence=0.9),
        _fact("手机壳", "出厂价", "3元", confidence=0.6),
    ]
    ranked = rank_facts(facts, query="", now=NOW, half_life_days=30, min_confidence=0.5, limit=5)
    assert ranked[0]["subject"] == "保温杯"
    assert len(ranked) == 2


def test_merge_digest_dedupes_and_drops_oldest_over_budget():
    """重复结论不重复写入，超预算时丢弃最早条目。"""
    digest = {
        "goal": "价格调研",
        "established": [
            {"text": "结论一", "evidence": ["DOC_1"]},
            {"text": "结论二", "evidence": ["DOC_2"]},
        ],
        "turns": 1,
    }
    merged = merge_digest(
        digest,
        new_claims=[{"text": "结论二", "evidence": []}, {"text": "结论三", "evidence": ["DOC_3"]}],
        source_documents=["DOC_3"],
        max_chars=140,
    )
    assert [item["text"] for item in merged["established"]] == ["结论二", "结论三"]
    assert "DOC_3" in merged["source_documents"]
    assert merged["turns"] == 2
