"""文档切分、分词、版本时效与多实体多样性排序纯领域算法（无配置/IO依赖）。"""

from __future__ import annotations

import hashlib
import re
from collections import deque
from collections.abc import Iterator
from typing import Any

from .context_budget import TokenProfile, estimate_tokens
from .entity_extraction import extract_entities

RRF_K = 60

_FENCE_RE = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_TABLE_SEP_RE = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+\s*$")
_HISTORY_QUERY_RE = re.compile(r"什么时候|以前|旧版|历史|差异|区别|变更|调整|改了")
_VERSION_TAG_RE = re.compile(
    r"(?<![A-Za-z0-9])V([0-9]{1,9}(?:\.[0-9]{1,9})*)(?![A-Za-z0-9])", re.IGNORECASE
)
_DATE_TAG_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_BASE_TITLE_STRIP_RE = re.compile(
    r"(?:V\d+(?:\.\d+)*|\d{4}-\d{2}-\d{2}|（[^）]*）|\([^\)]*\)|\s+)", re.IGNORECASE
)


def tokenize_zh(text: str) -> list[str]:
    """中文分词并返回规范化词条列表。"""
    import jieba

    return [x.casefold() for x in jieba.lcut(text) if x.strip() and (len(x) > 1 or x.isalnum())]


DEFAULT_TOKEN_PROFILE = TokenProfile(cjk_weight=1.0, other_chars_per_token=3.5)

_SEPARATOR_TOKENS = 1


def _take_prefix(text: str, max_tokens: int, profile: TokenProfile) -> tuple[str, str]:
    """按 Token 预算二分切出最长前缀，返回 (前缀, 剩余)。

    Args:
        text: 待切分文本。
        max_tokens: 前缀允许的最大 Token 数。
        profile: Token 估算参数。

    Returns:
        长度不超过预算的前缀与未消费的剩余文本。
    """
    low, high = 1, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle], profile=profile) <= max_tokens:
            low = middle
        else:
            high = middle - 1
    return text[:low], text[low:]


def _split_markdown_table(
    lines: list[str], max_tokens: int, profile: TokenProfile
) -> list[str] | None:
    """识别 Markdown 表格并在超预算切分时在每个新片重复表头与分隔线。"""
    if len(lines) < 3 or not (lines[0].startswith("|") and _TABLE_SEP_RE.match(lines[1])):
        return None
    header = f"{lines[0]}\n{lines[1]}"
    header_tokens = estimate_tokens(header, profile=profile)
    if header_tokens >= max_tokens:
        return None
    packed: list[str] = []
    current = header
    current_tokens = header_tokens
    for row in lines[2:]:
        row_tokens = estimate_tokens(row, profile=profile)
        if current != header and current_tokens + _SEPARATOR_TOKENS + row_tokens > max_tokens:
            packed.append(current)
            current = f"{header}\n{row}"
            current_tokens = header_tokens + _SEPARATOR_TOKENS + row_tokens
        else:
            current = f"{current}\n{row}"
            current_tokens += _SEPARATOR_TOKENS + row_tokens
    if current != header:
        packed.append(current)
    return packed or None


def _split_long_block(block: str, max_tokens: int, profile: TokenProfile) -> list[str]:
    """对超出预算的单块按表格表头、换行或中文句末标点细分，尽量不截断完整行或句子。"""
    if estimate_tokens(block, profile=profile) <= max_tokens:
        return [block]
    raw_lines = [line.strip() for line in block.splitlines() if line.strip()]
    table_chunks = _split_markdown_table(raw_lines, max_tokens, profile)
    if table_chunks is not None:
        return table_chunks
    units: list[str] = []
    for line in raw_lines:
        if estimate_tokens(line, profile=profile) <= max_tokens:
            units.append(line)
            continue
        for sentence in re.split(r"(?<=[。！？；\.\!\?;])\s*", line):
            sentence = sentence.strip()
            if not sentence:
                continue
            if estimate_tokens(sentence, profile=profile) <= max_tokens:
                units.append(sentence)
                continue
            remaining = sentence
            while remaining:
                prefix, remaining = _take_prefix(remaining, max_tokens, profile)
                units.append(prefix)
    packed: list[str] = []
    current = ""
    current_tokens = 0
    for unit in units:
        unit_tokens = estimate_tokens(unit, profile=profile)
        separator = (1 if current else 0) * _SEPARATOR_TOKENS
        if current and current_tokens + separator + unit_tokens > max_tokens:
            packed.append(current)
            current, current_tokens = unit, unit_tokens
        else:
            current = f"{current}\n{unit}" if current else unit
            current_tokens += separator + unit_tokens
    if current:
        packed.append(current)
    return packed


def _structural_blocks(text: str, max_tokens: int, profile: TokenProfile) -> list[str]:
    """保持代码块、表格块与段落边界完整地拆出基础语义单元。"""
    blocks: list[str] = []
    for part in _FENCE_RE.split(text):
        part = part.strip()
        if not part:
            continue
        if part.startswith("```") and part.endswith("```"):
            blocks.extend(_split_long_block(part, max_tokens, profile))
            continue
        for paragraph in re.split(r"\n{2,}", part):
            paragraph = paragraph.strip()
            if paragraph:
                blocks.extend(_split_long_block(paragraph, max_tokens, profile))
    return blocks


def _compose_chunk_prefix(context_header: str, breadcrumb: str) -> str:
    """组合文档级上下文摘要与章节面包屑为单行标签，兼顾召回与邻接边界匹配。"""
    parts = [
        part.strip().replace("[", "（").replace("]", "）")
        for part in (context_header, breadcrumb)
        if part and part.strip()
    ]
    return " | ".join(parts)


def _page_chunks(
    text: str,
    max_tokens: int,
    overlap_tokens: int,
    profile: TokenProfile,
    heading_stack: list[str] | None = None,
    context_header: str = "",
) -> Iterator[str]:
    """在页内聚合完整段落，跟踪章节标题面包屑与文档上下文并保留结尾重叠。"""
    trail = heading_stack if heading_stack is not None else ["", "", ""]
    blocks: deque[tuple[str, int]] = deque()
    size = 0
    chunk_breadcrumb = ""
    has_heading = False
    for block in _structural_blocks(text, max_tokens, profile):
        heading_match = (
            _HEADING_RE.match(block.splitlines()[0].strip()) if "\n" not in block.strip() else None
        )
        if heading_match:
            has_heading = True
            level = len(heading_match.group(1))
            trail[level - 1] = heading_match.group(2).strip()
            for idx in range(level, 3):
                trail[idx] = ""
            chunk_breadcrumb = " > ".join(part for part in trail if part)
        prefix = _compose_chunk_prefix(context_header, chunk_breadcrumb if has_heading else "")
        should_prefix = bool(
            prefix and (context_header.strip() or not heading_match) and prefix not in block
        )
        effective_block = block
        if should_prefix and not blocks:
            candidate_prefix = f"[{prefix}]\n{block}"
            if estimate_tokens(candidate_prefix, profile=profile) <= max_tokens:
                effective_block = candidate_prefix
        block_tokens = estimate_tokens(effective_block, profile=profile)
        separator = _SEPARATOR_TOKENS if blocks else 0
        if blocks and size + separator + block_tokens > max_tokens:
            yield "\n\n".join(item[0] for item in blocks)
            carry_limit = min(overlap_tokens, max(0, max_tokens - block_tokens - _SEPARATOR_TOKENS))
            while blocks and size > carry_limit:
                size -= blocks.popleft()[1]
                if blocks:
                    size -= _SEPARATOR_TOKENS
            if not blocks and should_prefix and f"[{prefix}]" not in effective_block:
                prefixed = f"[{prefix}]\n{effective_block}"
                if estimate_tokens(prefixed, profile=profile) <= max_tokens:
                    effective_block = prefixed
                    block_tokens = estimate_tokens(effective_block, profile=profile)
        size += block_tokens + (_SEPARATOR_TOKENS if blocks else 0)
        blocks.append((effective_block, block_tokens))
    if blocks:
        yield "\n\n".join(item[0] for item in blocks)


def split_document_chunks(
    pages: list[tuple[int, str]],
    doc_id: str,
    version: int,
    max_tokens: int,
    overlap_tokens: int,
    profile: TokenProfile | None = None,
    context_header: str = "",
) -> list[dict]:
    """按 token 预算、段落/表格/代码块边界聚合切片，注入文档上下文并保留相邻重叠。"""
    active_profile = profile or DEFAULT_TOKEN_PROFILE
    limit = max(64, int(max_tokens))
    overlap_budget = max(0, min(limit // 2, int(overlap_tokens)))

    result: list[dict] = []
    heading_stack = ["", "", ""]
    for page, raw_text in pages:
        for text in _page_chunks(
            (raw_text or "").strip(),
            limit,
            overlap_budget,
            active_profile,
            heading_stack,
            context_header=context_header,
        ):
            ordinal = len(result)
            cid = (
                "chunk_" + hashlib.sha256(f"{doc_id}:{version}:{ordinal}".encode()).hexdigest()[:24]
            )
            result.append({"id": cid, "ordinal": ordinal, "page": page, "text": text})
    return result


def norm_chunk_key(text: str) -> str:
    """全量正文归一化 SHA-256 指纹：忽略空白后对完整片段做精确去重。"""
    normalized = re.sub(r"\s+", "", text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def fuse_evidence_rounds(first: list[dict], second: list[dict], limit: int) -> list[dict]:
    """按两轮名次的倒数和合并证据，同分优先首轮及原分更高者，并更新融合分数。"""
    scores: dict[str, float] = {}
    prior_scores: dict[str, float] = {}
    documents: dict[str, dict] = {}
    for ranked in (first, second):
        seen = set()
        for rank, document in enumerate(ranked, start=1):
            chunk_id = document["chunk_id"]
            if chunk_id in seen:
                continue
            seen.add(chunk_id)
            documents.setdefault(chunk_id, document)
            prior_scores[chunk_id] = max(
                prior_scores.get(chunk_id, 0.0), float(document.get("score") or 0.0)
            )
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)
    ranked_ids = sorted(
        scores,
        key=lambda chunk_id: (round(scores[chunk_id], 8), prior_scores[chunk_id]),
        reverse=True,
    )
    return [
        (
            {**documents[chunk_id], "score": round(scores[chunk_id], 4)}
            if "score" in documents[chunk_id]
            else documents[chunk_id]
        )
        for chunk_id in ranked_ids[:limit]
    ]


def dedup_chunks_by_text(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """文本级去重：归一化指纹相同的切片只保留排序靠前的第一条。"""
    seen = set()
    out: list[dict[str, Any]] = []
    for c in chunks:
        key = norm_chunk_key(c["text"])
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def chunk_title(chunk: dict[str, Any], allowed: dict[str, Any] | None = None) -> str:
    """读取切片所属文档标题。"""
    if chunk.get("doc_title"):
        return str(chunk["doc_title"])
    if allowed and chunk.get("document_id") in allowed:
        return str(allowed[chunk["document_id"]].get("title") or "")
    return ""


def version_tuple(title: str, text: str) -> tuple:
    """提取文档版本与生效日期元信息：(major_ver, date_str)。"""
    probe = f"{title}\n{text[:200]}"
    versions = [
        tuple(int(part) for part in match.split(".")) for match in _VERSION_TAG_RE.findall(probe)
    ]
    dates = _DATE_TAG_RE.findall(probe)
    return (max(versions, default=()), max(dates) if dates else "")


def _recency_key(ver: tuple) -> tuple:
    """统一版本元组与生效日期的比较口径，确保纯日期新版本不被旧版本号压制。"""
    versions, date_str = ver
    padded = (versions + (0, 0, 0))[:3] if versions else ()
    return (date_str or "", padded)


def apply_recency_tiebreak(
    query: str, ranked: list, chunks: list, allowed: dict, boost: float
) -> list:
    """非历史对比问句下，同系列多版本文档温和提升最新版本权重。"""
    if boost <= 0 or len(ranked) < 2 or _HISTORY_QUERY_RE.search(query):
        return ranked
    families: dict[str, dict[str, tuple]] = {}
    for i, _ in ranked:
        c = chunks[int(i)]
        title = chunk_title(c, allowed)
        base = _BASE_TITLE_STRIP_RE.sub("", title)
        if len(base) < 2:
            continue
        ver = version_tuple(title, c["text"])
        if ver != ((), ""):
            prev = families.setdefault(base, {}).get(c["document_id"])
            if prev is None or _recency_key(ver) > _recency_key(prev):
                families[base][c["document_id"]] = ver

    multi_ver_docs: dict[str, float] = {}
    for _, doc_vers in families.items():
        unique_vers = set(doc_vers.values())
        if len(unique_vers) < 2:
            continue
        latest_key = max(_recency_key(v) for v in unique_vers)
        for did, v in doc_vers.items():
            multi_ver_docs[did] = boost if _recency_key(v) == latest_key else -boost

    if not multi_ver_docs:
        return ranked

    def _sort_key(pos_item):
        """计算多版本偏好重排的排序键。

        Args:
            pos_item: （原始位置，(切片下标, 分数)）二元组。

        Returns:
            含版本偏好加权与原始位置倒序的排序键。
        """
        pos, (idx, score) = pos_item
        base_score = score if score is not None else float(len(ranked) - pos) * 0.01
        did = chunks[int(idx)]["document_id"]
        return (base_score + multi_ver_docs.get(did, 0.0), -pos)

    reordered = sorted(enumerate(ranked), key=_sort_key, reverse=True)
    return [item for _, item in reordered]


def apply_entity_diversity(
    query: str,
    ranked: list,
    chunks: list,
    allowed: dict,
    limit: int,
    max_per_doc: int,
    entity_quota: int,
) -> list:
    """多实体对比问句下，先保底挑选覆盖不同提及实体的头部候选。"""
    entities = extract_entities(query)
    if len(entities) < 2 or entity_quota <= 0 or len(ranked) <= 1:
        return ranked

    selected = []
    selected_indices = set()
    per_doc: dict[str, int] = {}
    max_selected = min(limit, len(entities) * entity_quota)
    for round_idx in range(entity_quota):
        del round_idx
        for ent in entities:
            if len(selected) >= max_selected:
                break
            ent_u = ent.upper()
            picked = False
            for title_only in (True, False):
                for idx, score in ranked:
                    if idx in selected_indices:
                        continue
                    c = chunks[int(idx)]
                    did = c["document_id"]
                    if did not in allowed or per_doc.get(did, 0) >= max_per_doc:
                        continue
                    title_u = chunk_title(c, allowed).upper()
                    matched = (
                        ent_u in title_u
                        if title_only
                        else ent_u in f"{title_u}\n{c['text']}".upper()
                    )
                    if matched:
                        selected.append((idx, score))
                        selected_indices.add(idx)
                        per_doc[did] = per_doc.get(did, 0) + 1
                        picked = True
                        break
                if picked:
                    break
        if len(selected) >= max_selected:
            break

    for item in ranked:
        if item[0] not in selected_indices:
            selected.append(item)
    return selected
