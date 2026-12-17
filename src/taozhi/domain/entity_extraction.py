"""商品型号与实体标识抽取纯领域规则（零 IO 依赖）。"""

from __future__ import annotations

import re

_ENTITY_RE = re.compile(
    r"(?<![A-Za-z0-9.])[A-Za-z]{1,8}[-_]\d{1,6}[A-Za-z]?(?![A-Za-z0-9.])"
    r"|(?<![A-Za-z0-9.])[A-Z]{1,3}\d{1,4}[A-Z]?(?![A-Za-z0-9.])"
)
_EXACT_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{2,6}-\d{2,4}(?:-[A-Za-z0-9]{1,4})*(?![A-Za-z0-9])"
)
_EXACT_FIGURE_RE = re.compile(r"([图表])\s*(0?\d{1,2})(?![0-9])")
_IGNORED_PREFIXES = re.compile(r"^(?:V\d+|L[1-3]|H\d+|T\d+|PD\d+|QC\d+)$", re.IGNORECASE)


def extract_exact_identifiers(text: str) -> tuple[list[str], list[str]]:
    """提取问句中的多段业务编码（如 YL-040-03-A / GOV-003）与图表编号（如 图01 / 表01）。

    Args:
        text: 原始查询或待分析文本。

    Returns:
        去重保序的 (codes, figures) 二元组。
    """
    if not text:
        return [], []
    codes: list[str] = []
    seen_codes: set[str] = set()
    for raw in _EXACT_CODE_RE.findall(text):
        token = raw.strip()
        key = token.upper()
        if key not in seen_codes:
            seen_codes.add(key)
            codes.append(token)
    figures: list[str] = []
    seen_figs: set[tuple[str, int]] = set()
    for kind, num in _EXACT_FIGURE_RE.findall(text):
        fig_key = (kind, int(num))
        if fig_key not in seen_figs:
            seen_figs.add(fig_key)
            figures.append(f"{kind}{num}")
    return codes, figures


def extract_entities(text: str) -> list[str]:
    """从文本或提问中提取去重后的商品/型号标识，排除版本号与密级标记。"""
    if not text:
        return []
    seen = set()
    out: list[str] = []
    for raw in _ENTITY_RE.findall(text):
        token = raw.strip()
        if not token or _IGNORED_PREFIXES.match(token):
            continue
        key = token.upper()
        if key not in seen:
            seen.add(key)
            out.append(token)
    return out
