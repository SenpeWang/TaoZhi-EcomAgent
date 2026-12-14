"""上下文压缩：确定性归并优先，超预算时可选模型摘要，原始数据只留引用。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from taozhi.domain.context_budget import TokenProfile, estimate_tokens

Summarizer = Callable[[str], str]


@dataclass
class CompactionResult:
    """一次压缩的产物与计量。"""

    summary: str = ""
    kept: list[dict] = field(default_factory=list)
    kept_ids: list[str] = field(default_factory=list)
    dropped_ids: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    tokens_before: int = 0
    tokens_after: int = 0
    used_model: bool = False

    def to_dict(self) -> dict:
        """序列化为检查点可持久化的统计记录。"""
        return {
            "summary": self.summary,
            "kept_ids": list(self.kept_ids),
            "dropped_ids": list(self.dropped_ids),
            "refs": list(self.refs),
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "used_model": self.used_model,
        }


def _text_tokens(text: str, profile: TokenProfile) -> int:
    """估算文本 Token。"""
    return estimate_tokens(text, profile=profile)


_TRUNCATION_NOTE = "\n…（摘要已按预算截断，原始结果见证据编号与 scratch 文件）"


def _fit_summary(summary: str, *, budget_tokens: int, profile: TokenProfile) -> str:
    """把摘要与截断提示整体约束在 Token 预算内。"""
    if _text_tokens(summary, profile) <= budget_tokens:
        return summary
    note_tokens = _text_tokens(_TRUNCATION_NOTE, profile)
    if budget_tokens <= note_tokens:
        max_chars = max(0, int(budget_tokens / max(profile.cjk_weight, 0.01)))
        return summary[:max_chars]
    remaining_tokens = budget_tokens - note_tokens
    max_chars = max(1, int(remaining_tokens / max(profile.cjk_weight, 0.01)))
    clipped = summary[:max_chars]
    while clipped and _text_tokens(clipped + _TRUNCATION_NOTE, profile) > budget_tokens:
        clipped = clipped[: max(0, int(len(clipped) * 0.85))]
    return (clipped + _TRUNCATION_NOTE) if clipped else summary[:1]


def _finish(
    result: CompactionResult,
    *,
    budget_tokens: int,
    profile: TokenProfile,
    summarizer: Summarizer | None,
) -> CompactionResult:
    """按需调用模型摘要，失败回退确定性结果并计入保留原文 Token 预算。"""
    kept_text = "\n".join(
        str(item.get("summary") or item.get("preview") or "") for item in result.kept
    )
    kept_tokens = _text_tokens(kept_text, profile)
    summary_budget = max(1, budget_tokens - kept_tokens)
    if summarizer is not None and result.tokens_after > budget_tokens and result.summary:
        try:
            summarized = summarizer(result.summary).strip()
        except Exception:
            summarized = ""
        if summarized:
            result.summary = summarized
            result.used_model = True
    result.summary = _fit_summary(result.summary, budget_tokens=summary_budget, profile=profile)
    result.tokens_after = _text_tokens(result.summary, profile) + kept_tokens
    return result


def compact_evidence(
    evidence: Sequence[Mapping[str, Any]],
    *,
    budget_tokens: int,
    keep_recent: int,
    excerpt_chars: int,
    profile: TokenProfile,
    summarizer: Summarizer | None = None,
) -> CompactionResult:
    """把较早证据压成带证据编号的摘要，最近若干条保留原文。

    Args:
        evidence: 当前有效证据包。
        budget_tokens: 压缩后允许的 Token 上限。
        keep_recent: 保留原文的最近条数。
        excerpt_chars: 每条摘要保留的字符数。
        profile: Token 估算参数。
        summarizer: 可选的模型摘要回调，接收确定性摘要并返回更短摘要。

    Returns:
        压缩结果，含原文保留项、摘要、证据引用与前后 Token。
    """
    items = [dict(item) for item in evidence]
    keep = max(0, int(keep_recent))
    kept = items[-keep:] if keep else []
    older = items[: len(items) - len(kept)]
    before = sum(_text_tokens(str(item), profile) for item in items)
    lines: list[str] = []
    dropped: list[str] = []
    refs: list[str] = []
    for item in older:
        evidence_id = str(item.get("evidence_id") or "")
        role = str(item.get("role") or "")
        channel = str(item.get("channel") or "")
        status = str(item.get("status") or "")
        summary = str(item.get("summary") or "").replace("\n", " ")[: max(1, int(excerpt_chars))]
        metrics = "；".join(str(metric) for metric in (item.get("key_metrics") or []))
        line = f"- [{evidence_id}] {role}/{channel} 状态={status}：{summary}"
        if metrics:
            line += f"；关键数据：{metrics[: max(1, int(excerpt_chars))]}"
        lines.append(line)
        if evidence_id:
            dropped.append(evidence_id)
            refs.append(evidence_id)
    result = CompactionResult(
        summary="\n".join(lines),
        kept=kept,
        kept_ids=[str(item.get("evidence_id") or "") for item in kept],
        dropped_ids=dropped,
        refs=refs,
        tokens_before=before,
        tokens_after=_text_tokens("\n".join(lines), profile)
        + sum(_text_tokens(str(item), profile) for item in kept),
    )
    return _finish(result, budget_tokens=budget_tokens, profile=profile, summarizer=summarizer)


def needs_summary(result: CompactionResult, *, budget_tokens: int) -> bool:
    """判断确定性压缩后是否仍超出预算。"""
    return result.tokens_after > budget_tokens
