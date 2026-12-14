"""上下文预算与 Token 估算纯函数契约。"""

from __future__ import annotations

import pytest

from taozhi.domain.context_budget import (
    ContextBudget,
    TokenProfile,
    estimate_tokens,
    plan_sections,
)

PROFILE = TokenProfile(cjk_weight=1.0, other_chars_per_token=4.0)


def test_estimate_tokens_counts_cjk_and_ascii_separately():
    """中文按字计权，ASCII 按字符数折算，空文本记 0。"""
    assert estimate_tokens("", profile=PROFILE) == 0
    assert estimate_tokens("中文", profile=PROFILE) == 2
    assert estimate_tokens("abcdefgh", profile=PROFILE) == 2
    assert estimate_tokens("中文ab", profile=PROFILE) == 3


def test_context_budget_trigger_and_remaining():
    """预算按触发比例计算阈值，剩余空间不为负。"""
    budget = ContextBudget(limit_tokens=1000, compact_at=0.8)
    assert budget.trigger_tokens == 800
    assert budget.fits(800) is True
    assert budget.fits(801) is False
    assert budget.remaining(300) == 500
    assert budget.remaining(900) == 0


def test_plan_sections_compresses_low_priority_first():
    """预算内不压缩；超预算时按摘要→短期→长期→工作的顺序给出候选。"""
    budget = ContextBudget(limit_tokens=100, compact_at=0.5)
    assert plan_sections({"working": 10, "short_term": 40}, budget) == []
    sections = {"working": 10, "long_term": 20, "short_term": 40, "digest": 5}
    assert plan_sections(sections, budget) == ["digest", "short_term", "long_term", "working"]


def test_invalid_parameters_are_rejected():
    """非法估算参数与预算必须显式报错。"""
    with pytest.raises(ValueError):
        TokenProfile(cjk_weight=0, other_chars_per_token=4)
    with pytest.raises(ValueError):
        ContextBudget(limit_tokens=0, compact_at=0.5)
    with pytest.raises(ValueError):
        ContextBudget(limit_tokens=100, compact_at=0)
