"""切片契约：token 预算、递归边界、重叠与页码保留。"""
from __future__ import annotations

from taozhi.domain.context_budget import TokenProfile, estimate_tokens
from taozhi.domain.ranking import (
    DEFAULT_TOKEN_PROFILE,
    split_document_chunks,
)

PROFILE = TokenProfile(cjk_weight=1.0, other_chars_per_token=3.5)


def _tokens(text: str) -> int:
    """按默认 profile 估算 token。"""
    return estimate_tokens(text, profile=PROFILE)


def test_chunks_respect_token_budget_for_long_chinese_text():
    """长中文正文切出的每片都不得超过 token 预算。"""
    text = "本产品支持二十瓦快充并附带过流保护。" * 200
    chunks = split_document_chunks([(1, text)], "DOC_001", 1, max_tokens=384, overlap_tokens=64)
    assert len(chunks) > 1
    assert all(_tokens(chunk["text"]) <= 384 for chunk in chunks)
    assert [chunk["ordinal"] for chunk in chunks] == list(range(len(chunks)))
    assert {chunk["page"] for chunk in chunks} == {1}
    assert len({chunk["id"] for chunk in chunks}) == len(chunks)


def test_default_profile_matches_config_defaults():
    """领域默认 profile 与配置默认的 token 估算参数一致。"""
    assert DEFAULT_TOKEN_PROFILE == PROFILE


def test_overlap_reuses_tail_paragraph_within_budget():
    """重叠只在预算内回带上一片的结尾段落，且不超过重叠预算。"""
    paragraphs = [f"第{index}段说明文字，用于验证重叠边界。" for index in range(12)]
    text = "\n\n".join(paragraphs)
    chunks = split_document_chunks([(1, text)], "DOC_002", 1, max_tokens=120, overlap_tokens=40)
    assert len(chunks) > 1
    for previous, current in zip(chunks, chunks[1:]):
        previous_blocks = previous["text"].split("\n\n")
        current_blocks = current["text"].split("\n\n")
        overlap_blocks = []
        for block in current_blocks:
            if block in previous_blocks:
                overlap_blocks.append(block)
            else:
                break
        assert overlap_blocks
        assert previous_blocks[-len(overlap_blocks):] == overlap_blocks
        assert _tokens("\n\n".join(overlap_blocks)) <= 40


def test_pages_are_never_merged_across_boundaries():
    """不同页面的正文不得合并进同一片，页码保持原值。"""
    chunks = split_document_chunks(
        [(1, "第一页内容。"), (2, "第二页内容。")], "DOC_003", 1, max_tokens=384, overlap_tokens=64)
    assert [(chunk["page"], chunk["text"]) for chunk in chunks] == [
        (1, "第一页内容。"),
        (2, "第二页内容。"),
    ]


def test_long_single_line_falls_back_to_token_budget_slices():
    """无换行与句末标点的超长行按 token 预算切片。"""
    text = "A" * 4000
    chunks = split_document_chunks([(1, text)], "DOC_004", 1, max_tokens=128, overlap_tokens=16)
    assert len(chunks) > 1
    assert all(_tokens(chunk["text"]) <= 128 for chunk in chunks)
    assert "".join(chunk["text"] for chunk in chunks).startswith("A" * 128)


def test_code_fence_stays_in_one_chunk_when_it_fits():
    """代码围栏在预算内保持完整，不被段落切分打断。"""
    code = "```python\n" + "\n".join(f"value_{index} = {index}" for index in range(10)) + "\n```"
    text = "说明段落。\n\n" + code + "\n\n结尾段落。"
    chunks = split_document_chunks([(1, text)], "DOC_005", 1, max_tokens=512, overlap_tokens=64)
    assert any(code in chunk["text"] for chunk in chunks)


def test_minimum_budget_is_enforced():
    """预算过小时按最低 64 token 执行，避免产生空切片或无限切分。"""
    chunks = split_document_chunks([(1, "短文本"), ("2", "另一页")], "DOC_006", 1, 8, 4)
    assert len(chunks) == 2
    assert [chunk["page"] for chunk in chunks] == [1, "2"]