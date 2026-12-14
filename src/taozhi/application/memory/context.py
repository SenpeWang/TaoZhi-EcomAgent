"""短期上下文窗口：分段渲染、Token 计量与预算构造。"""

from __future__ import annotations

from dataclasses import dataclass, field

from taozhi.config import Settings
from taozhi.domain.context_budget import ContextBudget, TokenProfile, estimate_tokens


@dataclass
class ContextWindow:
    """一轮 prompt 的分段内容，用于统一计量与裁剪。"""

    sections: dict[str, str] = field(default_factory=dict)

    def tokens(self, *, profile: TokenProfile) -> dict[str, int]:
        """返回每段的 Token 估算。"""
        return {
            name: estimate_tokens(text, profile=profile) for name, text in self.sections.items()
        }

    def total_tokens(self, *, profile: TokenProfile) -> int:
        """返回所有段合计 Token。"""
        return sum(self.tokens(profile=profile).values())

    def render(self) -> str:
        """按插入顺序拼接非空段。"""
        return "\n\n".join(text for text in self.sections.values() if text)


def token_profile(settings: Settings) -> TokenProfile:
    """按运行时配置构造 Token 估算参数。"""
    return TokenProfile(
        cjk_weight=float(settings.token_estimate_cjk_weight),
        other_chars_per_token=float(settings.token_estimate_other_chars),
    )


def context_budget(settings: Settings) -> ContextBudget:
    """按运行时配置构造上下文预算。"""
    return ContextBudget(
        limit_tokens=int(settings.context_budget_tokens),
        compact_at=float(settings.context_compact_threshold),
    )
