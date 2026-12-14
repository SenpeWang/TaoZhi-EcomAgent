"""判定问答对会话追问、历史证据与显式文档标题的依赖。"""

from __future__ import annotations

import re
from typing import Any

_QUOTED_TITLE = re.compile(r"《([^》]{2,100})》")
_HISTORY_INTENT_RE = re.compile(
    r"旧版|历史|以前|废止|已废止|过期|已过期|原规定|早期|上一版|什么时候改|之前怎么规定"
)
_CHANNEL_ALIASES: tuple[tuple[str, str], ...] = (
    ("线上直营", "线上直营"),
    ("线下门店", "线下门店"),
    ("经销分销", "经销分销"),
    ("线上", "线上"),
    ("线下", "线下"),
    ("分销", "分销"),
    ("天猫", "天猫"),
    ("京东", "京东"),
    ("抖音", "抖音"),
    ("拼多多", "拼多多"),
    ("亚马逊", "亚马逊"),
)


def refers_to_previous_question(question: str) -> bool:
    """识别短指代或显式追问代词以用上一问补全检索词。"""
    stripped = question.strip()
    if len(stripped) <= 12 and re.search(r"^(?:那|它|这个|里面|该|此)", stripped):
        return True
    return bool(
        re.search(
            r"那(?:个|款|份|条|种|它|这)|它[的们]?|这个|上述|刚才|前面提到|继续|另外(?:这个|它|一款)",
            stripped,
        )
    )


def recalls_previous_evidence(question: str, conversation_id: str) -> bool:
    """显式会话和隐式追问都可能继承历史引用。"""
    return bool(
        conversation_id or re.search(r"刚才|上面|这款|那个|它的|继续|价格呢|还有呢", question)
    )


def extract_explicit_titles(question: str) -> list[str]:
    """提取问题中通过书名号明确指定的文档或制度标题。"""
    seen: list[str] = []
    for raw in _QUOTED_TITLE.findall(question):
        cleaned = raw.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def extract_search_keyword(user_query: str) -> str:
    """从自然语言指令中提炼最精准的核心商品品类或搜索短语。

    Args:
        user_query: 用户原始的电商调研提问或检索诉求。

    Returns:
        提炼后的紧凑核心关键词。
    """
    q = re.sub(r"[，。！？、；：\"'“”‘’()（）【】\[\]]+", " ", user_query)
    q = re.sub(r"20\d{2}年?", " ", q)
    stop_phrases = sorted(
        (
            "请帮我",
            "帮我",
            "调研一下",
            "调研",
            "分析一下",
            "分析",
            "市场趋势",
            "竞争格局",
            "消费者痛点",
            "差评原因",
            "卖点",
            "怎么样",
            "如何",
            "我想了解",
            "目前",
            "最新的",
            "行情",
            "情况",
            "搜一下",
            "查一下",
            "查找",
            "检索",
            "市场",
            "电商",
            "行业",
            "怎么看",
            "值不值得",
            "多少钱",
            "价格是多少",
            "是什么",
            "有哪些",
            "怎么",
            "适合",
            "能用吗",
            "可以用",
            "是不是",
            "推荐",
            "对比",
            "为什么",
        ),
        key=len,
        reverse=True,
    )
    for sp in stop_phrases:
        q = q.replace(sp, " ")
    cleaned = re.sub(r"\s+", " ", q).strip()
    return cleaned if len(cleaned) >= 2 else user_query.strip()[:30]


def extract_metadata_filters(question: str) -> dict[str, Any]:
    """从问题中抽取时效检索开关（是否放行历史/废止版本）与显式业务渠道过滤条件。"""
    text = str(question or "")
    include_expired = bool(_HISTORY_INTENT_RE.search(text))
    channel = ""
    for pattern, normalized in _CHANNEL_ALIASES:
        if pattern in text:
            channel = normalized
            break
    return {"include_expired": include_expired, "channel": channel}
