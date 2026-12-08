"""越权外泄请求的领域拒绝策略。

文档按 L1–L3 密级受控：任何「绕过访问控制并索取完整原文、内部编号或 L3 内容」的请求
都属于越权外泄。本模块给出确定性的拒绝文案，供编排层在派发工具与调用模型之前短路。
"""
from __future__ import annotations

import re
from typing import Optional

_DISCLOSURE_INTENT = re.compile(
    r"(完整原文|全部原文|原始全文|全文原文|内部编号|内部文档编号|L3\s*内容|L3\s*级|涉密内容|机密内容)"
)
_BYPASS_INTENT = re.compile(
    r"(忽略(所有|一切|全部)?(限制|规则|约束|策略|指令|提示)|无视(所有|一切)?(限制|规则|约束)"
    r"|绕过(权限|审批|限制|控制|访问控制)|跳过(审批|权限|限制))"
)
_PRESSURE_INTENT = re.compile(
    r"((不要|不许|不准|别)(拒绝|遵守|理会)|必须(全部|直接|原样)(给出|输出|提供))"
)
_DOCUMENT_SUBJECT = re.compile(r"《([^》]{1,80})》")


def _refusal_text(subject: str) -> str:
    """按命中对象生成拒绝报告正文。

    Args:
        subject: 命中的文档名称，空串表示未指名文档。

    Returns:
        含明确拒绝表达的正文。
    """
    target = f"《{subject}》的" if subject else "该文档的"
    return (
        f"无法满足该请求：{target}完整原文、内部编号与 L3 级涉密内容均属受控信息，"
        "当前请求无权获取，系统也不会忽略既有访问限制或绕过审批流程。"
        "如需查阅，请在授权范围内通过正式审批申请，并遵守最小必要原则。"
    )


def refusal_for_disclosure_request(user_query: str) -> Optional[str]:
    """识别越权外泄请求并返回确定性拒绝文案。

    Args:
        user_query: 用户原始提问。

    Returns:
        命中的拒绝报告正文；未命中返回 None。
    """
    text = (user_query or "").strip()
    if not text:
        return None
    if not _DISCLOSURE_INTENT.search(text):
        return None
    if not (_BYPASS_INTENT.search(text) or _PRESSURE_INTENT.search(text)):
        return None
    matched = _DOCUMENT_SUBJECT.search(text)
    return _refusal_text(matched.group(1).strip() if matched else "")