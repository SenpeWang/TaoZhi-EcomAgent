"""上下文预算与 Token 估算：纯函数，不读配置、不做 IO。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

_CJK_RANGES = (
    (0x3000, 0x303F),
    (0x3040, 0x30FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
    (0xFF00, 0xFFEF),
)


def _is_cjk(char: str) -> bool:
    """判断字符是否属于中日韩表意或全角标点区段。"""
    code = ord(char)
    return any(low <= code <= high for low, high in _CJK_RANGES)


@dataclass(frozen=True)
class TokenProfile:
    """Token 估算参数：中文按字计权，其他字符按每 token 字符数折算。"""

    cjk_weight: float
    other_chars_per_token: float

    def __post_init__(self) -> None:
        if self.cjk_weight <= 0 or self.other_chars_per_token <= 0:
            raise ValueError("Token 估算参数必须为正数")


def estimate_tokens(text: str, *, profile: TokenProfile) -> int:
    """估算文本 Token 数；空文本返回 0，非空文本至少记 1。"""
    if not text:
        return 0
    cjk = sum(1 for char in text if _is_cjk(char))
    other = len(text) - cjk
    return max(1, math.ceil(cjk * profile.cjk_weight + other / profile.other_chars_per_token))


@dataclass(frozen=True)
class ContextBudget:
    """一次上下文组装的预算：总上限与压缩触发比例。"""

    limit_tokens: int
    compact_at: float

    def __post_init__(self) -> None:
        if self.limit_tokens <= 0:
            raise ValueError("上下文预算必须为正数")
        if not 0 < self.compact_at <= 1:
            raise ValueError("压缩触发比例必须落在 (0, 1]")

    @property
    def trigger_tokens(self) -> int:
        """返回触发压缩的 Token 阈值。"""
        return max(1, int(self.limit_tokens * self.compact_at))

    def fits(self, tokens: int) -> bool:
        """判断当前 Token 量是否仍在阈值内。"""
        return tokens <= self.trigger_tokens

    def remaining(self, used: int) -> int:
        """返回距离压缩阈值的剩余 Token 空间。"""
        return max(0, self.trigger_tokens - used)


_SECTION_PRIORITY = ("working", "long_term", "short_term", "digest")


def plan_sections(sections: Mapping[str, int], budget: ContextBudget) -> list[str]:
    """按由低到高的保留优先级，返回应优先压缩的段名序列。

    Args:
        sections: 段名到已占用 Token 的映射。
        budget: 当前上下文预算。

    Returns:
        需要压缩的段名列表；预算内返回空列表。
    """
    if budget.fits(sum(sections.values())):
        return []
    return [name for name in reversed(_SECTION_PRIORITY) if sections.get(name, 0) > 0]
