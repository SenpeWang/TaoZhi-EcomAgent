"""长期记忆排序与会话摘要合并：纯函数，不读配置、不做 IO。"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

_TERM_SPLIT = re.compile(r"[\s,，。;；、/|:：()（）\[\]【】\-_]+")
_SUBJECT_WEIGHT = 3.0
_PREDICATE_WEIGHT = 2.0
_OBJECT_WEIGHT = 1.0
_RECENCY_WEIGHT = 0.5
_DIGEST_ITEM_OVERHEAD = 48
_DIGEST_BASE_OVERHEAD = 32


def _terms(query: str) -> list[str]:
    """把查询拆成去重后的关键词，兼容中英文混合写法。"""
    terms: list[str] = []
    for term in _TERM_SPLIT.split(str(query or "").casefold()):
        if len(term) >= 2 and term not in terms:
            terms.append(term)
    return terms


def _updated_at(value: Any) -> datetime | None:
    """解析事实更新时间；缺失或非法时返回 None（按最旧处理）。"""
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _decay(entry: Mapping[str, Any], now: datetime, half_life_days: float) -> float:
    """按半衰期计算时间衰减系数，缺失时间或非法半衰期按 0 处理。"""
    if not math.isfinite(half_life_days) or half_life_days <= 0:
        return 0.0
    stamp = _updated_at(entry.get("updated_at"))
    if stamp is None:
        return 0.0
    ref_now = now
    if stamp.tzinfo is None and ref_now.tzinfo is not None:
        stamp = stamp.replace(tzinfo=ref_now.tzinfo)
    elif stamp.tzinfo is not None and ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
        stamp = stamp.astimezone(timezone.utc)
    age_days = max(0.0, (ref_now - stamp).total_seconds() / 86400.0)
    return 0.5 ** (age_days / half_life_days)


def _hit_score(entry: Mapping[str, Any], terms: Sequence[str]) -> float:
    """按主体、关系与取值的命中位置计分。"""
    subject = str(entry.get("subject") or "").casefold()
    predicate = str(entry.get("predicate") or "").casefold()
    obj = str(entry.get("object") or "").casefold()
    score = 0.0
    for term in terms:
        if term in subject:
            score += _SUBJECT_WEIGHT
        if term in predicate:
            score += _PREDICATE_WEIGHT
        if term in obj:
            score += _OBJECT_WEIGHT
    return score


def rank_facts(
    facts: Iterable[Mapping[str, Any]],
    *,
    query: str,
    now: datetime,
    half_life_days: float,
    min_confidence: float,
    limit: int,
) -> list[dict]:
    """按关键词命中、置信度与时间衰减排序去重后的长期事实。

    Args:
        facts: 原始事实条目（记忆文件反序列化结果）。
        query: 检索关键词；为空时只按置信度与时效排序。
        now: 排序基准时刻。
        half_life_days: 时间衰减半衰期（天）。
        min_confidence: 低于该置信度的事实直接丢弃。
        limit: 返回条数上限。

    Returns:
        相关度降序的条目列表，同主体同关系只保留最高分项。
    """
    terms = _terms(query)
    best: dict[tuple[str, str], tuple[float, dict]] = {}
    for raw in facts:
        try:
            confidence = float(raw.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if not math.isfinite(confidence) or confidence < min_confidence:
            continue
        hits = _hit_score(raw, terms) if terms else 0.0
        if terms and hits <= 0:
            continue
        score = hits + confidence + _RECENCY_WEIGHT * _decay(raw, now, half_life_days)
        key = (str(raw.get("subject") or ""), str(raw.get("predicate") or ""))
        current = best.get(key)
        if current is None or score > current[0]:
            best[key] = (score, dict(raw))
    ranked = sorted(best.values(), key=lambda item: item[0], reverse=True)
    return [entry for _, entry in ranked[: max(0, int(limit))]]


def _digest_size(
    established: Sequence[Mapping[str, Any]],
    documents: Sequence[str],
    open_questions: Sequence[str] = (),
) -> int:
    """估算会话摘要的字符占用量，用于执行预算裁剪。"""
    total = _DIGEST_BASE_OVERHEAD + sum(len(str(item)) for item in documents)
    total += sum(len(str(item)) for item in open_questions)
    return total + sum(
        len(str(item.get("text") or "")) + _DIGEST_ITEM_OVERHEAD for item in established
    )


def merge_digest(
    digest: Mapping[str, Any] | None,
    *,
    new_claims: Sequence[Mapping[str, Any]],
    source_documents: Sequence[str],
    max_chars: int,
) -> dict:
    """把本轮已核验结论合并进会话摘要，超出预算时丢弃最早条目。

    Args:
        digest: 既有摘要，可为空。
        new_claims: 本轮已核验结论，每项含 text 与 evidence 编号。
        source_documents: 本轮引用的文档编号，用于保留可追溯来源。
        max_chars: 摘要总字符预算。

    Returns:
        合并后的新摘要字典，不修改入参。
    """
    base = dict(digest or {})
    established = [
        dict(item) for item in (base.get("established") or []) if isinstance(item, Mapping)
    ]
    seen = {str(item.get("text") or "").strip() for item in established}
    for raw in new_claims:
        text = str(raw.get("text") or "").strip()
        if not text or text in seen:
            continue
        evidence = [str(item) for item in (raw.get("evidence") or []) if item]
        established.append({"text": text, "evidence": evidence})
        seen.add(text)
    open_questions = [str(item) for item in (base.get("open_questions") or []) if item]
    documents = [str(item) for item in (base.get("source_documents") or []) if item]
    for document in source_documents:
        if document and str(document) not in documents:
            documents.append(str(document))
    while len(established) > 1 and _digest_size(established, documents, open_questions) > max_chars:
        established.pop(0)
        referenced = {str(ev) for item in established for ev in item.get("evidence") or ()}
        documents = [doc for doc in documents if doc in referenced or doc in source_documents]
    return {
        "goal": str(base.get("goal") or ""),
        "established": established,
        "open_questions": open_questions,
        "source_documents": documents,
        "turns": int(base.get("turns") or 0) + 1,
    }
