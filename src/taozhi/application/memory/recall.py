"""长期记忆召回与会话摘要渲染：只做端口调用与文本编排。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from taozhi.domain import telemetry
from taozhi.domain.interfaces.memory import MemoryStore


def recall_long_term(
    *,
    store: MemoryStore,
    query: str,
    limit: int,
    min_confidence: float,
    half_life_days: float,
) -> list[dict]:
    """调用租户记忆库召回长期事实；失败时返回空列表并记录诊断。

    Args:
        store: 租户记忆库端口。
        query: 检索关键词。
        limit: 返回条数上限。
        min_confidence: 最低置信度。
        half_life_days: 时间衰减半衰期（天）。

    Returns:
        排序后的长期事实列表。
    """
    try:
        return store.recall_facts(
            query=query, limit=limit, min_confidence=min_confidence, half_life_days=half_life_days
        )
    except Exception as exc:
        telemetry.record_diagnostic("storage.memory", "skipped", exc)
        return []


def render_long_term(facts: Sequence[Mapping[str, Any]], *, max_chars: int) -> str:
    """把长期事实渲染成带来源与时效的提示块，超出字符预算时如实截断。"""
    lines: list[str] = []
    for fact in facts:
        subject = str(fact.get("subject") or "")
        predicate = str(fact.get("predicate") or "")
        value = str(fact.get("object") or "").replace("\n", " ")
        confidence = fact.get("confidence")
        updated = str(fact.get("updated_at") or "")[:10]
        source = str(fact.get("source") or "")
        refs = "、".join(str(item) for item in (fact.get("source_refs") or []))
        line = f"- {subject} | {predicate} | {value}（置信度 {confidence}，更新 {updated}，来源 {source}"
        line += f"，引用 {refs}）" if refs else "）"
        lines.append(line)
    text = "\n".join(lines)
    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n…（长期记忆已按预算截断）"
    return text


def render_digest(digest: Mapping[str, Any] | None, *, max_chars: int) -> str:
    """把会话摘要渲染成「非证据」提示块。"""
    data = dict(digest or {})
    lines: list[str] = []
    for item in data.get("established") or []:
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        evidence = "、".join(str(value) for value in (item.get("evidence") or []) if value)
        lines.append(f"- {text}" + (f"（来源 {evidence}）" if evidence else ""))
    content = "\n".join(lines)
    if max_chars > 0 and len(content) > max_chars:
        content = content[:max_chars].rsplit("\n", 1)[0] + "\n…（会话摘要已按预算截断）"
    return content


def digest_claims(
    findings: Sequence[Mapping[str, Any]], evidence: Sequence[Mapping[str, Any]]
) -> list[dict]:
    """把本轮专家结论整理为会话摘要条目，保留对应文档编号。

    Args:
        findings: 专家核验结论，含 claim 与 evidence_index。
        evidence: 本轮证据列表，用于把下标映射回文档编号。

    Returns:
        含 text 与 evidence 的摘要条目列表。
    """
    claims: list[dict] = []
    for finding in findings:
        if not isinstance(finding, Mapping):
            continue
        text = str(finding.get("claim") or "").strip()
        if not text:
            continue
        index = finding.get("evidence_index")
        documents: list[str] = []
        if isinstance(index, int) and 0 <= index < len(evidence):
            document = evidence[index].get("document_id")
            if document:
                documents.append(str(document))
        claims.append({"text": text, "evidence": documents})
    return claims
