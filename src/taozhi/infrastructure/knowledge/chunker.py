"""基础设施级结构感知切片与精确 Token 计数：基于 tiktoken 与 langchain-text-splitters。"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections import deque
from collections.abc import Iterator

import tiktoken
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from taozhi.domain.context_budget import estimate_tokens
from taozhi.domain.interfaces.documents import ChunkSpec, DocumentChunker
from taozhi.domain.ranking import DEFAULT_TOKEN_PROFILE

_LOG = logging.getLogger(__name__)
_ENCODING_LOCK = threading.Lock()
_ENCODING = None
_ENCODING_FAILED = False

_HEADERS_TO_SPLIT = [("#", "h1"), ("##", "h2"), ("###", "h3")]
_FENCE_RE = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)
_HEADING_INLINE_RE = re.compile(r"^(#{1,3}\s+[^\n]+?)[ \t]*\n(?!\n)", re.MULTILINE)
_HEADING_LINE_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_TABLE_SEP_RE = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+\s*$")
_PROSE_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", ". ", "! ", "? ", "; ", " ", ""]
_SEPARATOR_TOKENS = 1


def _get_encoding():
    """懒加载并缓存 tiktoken cl100k_base 编码器；离线不可用时记录一次告警并回退启发式估算。"""
    global _ENCODING, _ENCODING_FAILED
    if _ENCODING is not None or _ENCODING_FAILED:
        return _ENCODING
    with _ENCODING_LOCK:
        if _ENCODING is not None or _ENCODING_FAILED:
            return _ENCODING
        try:
            _ENCODING = tiktoken.get_encoding("cl100k_base")
        except Exception as exc:
            _ENCODING_FAILED = True
            _LOG.warning("tiktoken 编码器加载失败，回退领域估算口径（%s）", type(exc).__name__)
        return _ENCODING


def count_tokens(text: str) -> int:
    """使用 tiktoken 计算文本 Token 数；空文本返回 0，非空至少返回 1。

    Args:
        text: 待统计的文本。

    Returns:
        精确 Token 数量。
    """
    if not text:
        return 0
    encoding = _get_encoding()
    if encoding is None:
        return estimate_tokens(text, profile=DEFAULT_TOKEN_PROFILE)
    return max(1, len(encoding.encode(text, disallowed_special=())))


def _compose_chunk_prefix(context_header: str, breadcrumb: str) -> str:
    """组合文档上下文与章节面包屑标签。"""
    parts = [
        part.strip().replace("[", "（").replace("]", "）")
        for part in (context_header, breadcrumb)
        if part and part.strip()
    ]
    return " | ".join(parts)


def _split_markdown_table(lines: list[str], max_tokens: int) -> list[str] | None:
    """切分超长 Markdown 表格，确保每片自动重复表头与分隔线。"""
    if len(lines) < 3 or not (lines[0].startswith("|") and _TABLE_SEP_RE.match(lines[1])):
        return None
    header = f"{lines[0]}\n{lines[1]}"
    header_tokens = count_tokens(header)
    if header_tokens >= max_tokens:
        return None
    packed: list[str] = []
    current = header
    current_tokens = header_tokens
    for row in lines[2:]:
        row_tokens = count_tokens(row)
        if header_tokens + _SEPARATOR_TOKENS + row_tokens > max_tokens:
            return None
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


def _split_long_block(
    block: str, max_tokens: int, text_splitter: RecursiveCharacterTextSplitter
) -> list[str]:
    """对超出预算的块优先按完整表格行切分，其余交由 RecursiveCharacterTextSplitter。"""
    if count_tokens(block) <= max_tokens:
        return [block]
    raw_lines = [line.strip() for line in block.splitlines() if line.strip()]
    table_chunks = _split_markdown_table(raw_lines, max_tokens)
    if table_chunks is not None:
        return table_chunks
    parts = [part.strip() for part in text_splitter.split_text(block) if part.strip()]
    if parts and all(count_tokens(part) <= max_tokens for part in parts):
        return parts
    hard_parts: list[str] = []
    for unit in parts or [block]:
        if count_tokens(unit) <= max_tokens:
            hard_parts.append(unit)
            continue
        remaining = unit
        while remaining:
            low, high = 1, len(remaining)
            while low < high:
                middle = (low + high + 1) // 2
                if count_tokens(remaining[:middle]) <= max_tokens:
                    low = middle
                else:
                    high = middle - 1
            hard_parts.append(remaining[:low])
            remaining = remaining[low:]
    return hard_parts


def _structural_blocks(
    section_text: str, max_tokens: int, text_splitter: RecursiveCharacterTextSplitter
) -> list[str]:
    """保持代码围栏与 Markdown 表格边界完整地拆出可打包段落单元。"""
    blocks: list[str] = []
    for part in _FENCE_RE.split(section_text):
        part = part.strip()
        if not part:
            continue
        if part.startswith("```") and part.endswith("```"):
            blocks.extend(_split_long_block(part, max_tokens, text_splitter))
            continue
        normalized_part = _HEADING_INLINE_RE.sub(r"\1\n\n", part)
        for paragraph in re.split(r"\n{2,}", normalized_part):
            paragraph = paragraph.strip()
            if paragraph:
                blocks.extend(_split_long_block(paragraph, max_tokens, text_splitter))
    return blocks


def _update_heading_stack(heading_stack: list[str], metadata: dict) -> bool:
    """根据 MarkdownHeaderTextSplitter 抽取的标题层级更新跨页标题面包屑栈。"""
    has_heading = False
    for index, key in enumerate(("h1", "h2", "h3")):
        value = metadata.get(key)
        if value:
            has_heading = True
            heading_stack[index] = str(value).strip()
            for deeper in range(index + 1, 3):
                if not metadata.get(("h1", "h2", "h3")[deeper]):
                    heading_stack[deeper] = ""
    return has_heading


class StructureAwareChunker(DocumentChunker):
    """结合 Markdown 标题层级切分、表格/围栏保护与 tiktoken 预算的结构感知切片器。"""

    def __init__(self) -> None:
        self._header_splitter = MarkdownHeaderTextSplitter(
            headers_to_split_on=_HEADERS_TO_SPLIT,
            strip_headers=False,
        )

    def _page_chunks(
        self,
        raw_text: str,
        max_tokens: int,
        overlap_tokens: int,
        heading_stack: list[str],
        context_header: str,
        text_splitter: RecursiveCharacterTextSplitter,
    ) -> Iterator[str]:
        """在单个物理页内按标题、表格与段落聚合切片，禁止跨页合并并保留结尾重叠。"""
        if not raw_text:
            return
        sections = self._header_splitter.split_text(raw_text)
        if not sections:
            return
        blocks: deque[tuple[str, int]] = deque()
        size = 0
        for section in sections:
            section_has_heading = _update_heading_stack(heading_stack, section.metadata or {})
            breadcrumb = " > ".join(part for part in heading_stack if part)
            for block in _structural_blocks(section.page_content, max_tokens, text_splitter):
                is_heading_only = bool(
                    "\n" not in block.strip() and _HEADING_LINE_RE.match(block.strip())
                )
                section_has_heading or None
                prefix = _compose_chunk_prefix(context_header, breadcrumb)
                should_prefix = bool(
                    prefix
                    and (context_header.strip() or not is_heading_only)
                    and prefix not in block
                )
                effective_block = block
                if should_prefix and not blocks:
                    candidate_prefix = f"[{prefix}]\n{block}"
                    if count_tokens(candidate_prefix) <= max_tokens:
                        effective_block = candidate_prefix
                block_tokens = count_tokens(effective_block)
                separator = _SEPARATOR_TOKENS if blocks else 0
                if blocks and size + separator + block_tokens > max_tokens:
                    yield "\n\n".join(item[0] for item in blocks)
                    carry_limit = min(
                        overlap_tokens, max(0, max_tokens - block_tokens - _SEPARATOR_TOKENS)
                    )
                    while blocks and size > carry_limit:
                        size -= blocks.popleft()[1]
                        if blocks:
                            size -= _SEPARATOR_TOKENS
                    if not blocks and should_prefix and f"[{prefix}]" not in effective_block:
                        prefixed = f"[{prefix}]\n{effective_block}"
                        if count_tokens(prefixed) <= max_tokens:
                            effective_block = prefixed
                            block_tokens = count_tokens(effective_block)
                size += block_tokens + (_SEPARATOR_TOKENS if blocks else 0)
                blocks.append((effective_block, block_tokens))
        if blocks:
            yield "\n\n".join(item[0] for item in blocks)

    def split(
        self,
        pages: list[tuple[int, str]],
        doc_id: str,
        version: int,
        *,
        max_tokens: int,
        overlap_tokens: int,
        context_header: str = "",
    ) -> list[ChunkSpec]:
        """按结构边界与 tiktoken Token 预算把分页文档切分为稳定编号切片。

        Args:
            pages: `(页码, 正文)` 列表。
            doc_id: 文档编号。
            version: 文档版本号。
            max_tokens: 单切片允许的最大 Token 数（下限 64）。
            overlap_tokens: 相邻同页切片间保留的重叠 Token 预算。
            context_header: 注入页首的文档标题与分类上下文前缀。

        Returns:
            有序的 `ChunkSpec` 列表。
        """
        limit = max(64, int(max_tokens))
        overlap_budget = max(0, min(limit // 2, int(overlap_tokens)))
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=limit,
            chunk_overlap=0,
            length_function=count_tokens,
            separators=_PROSE_SEPARATORS,
        )
        result: list[ChunkSpec] = []
        heading_stack = ["", "", ""]
        for page, raw_text in pages:
            for text in self._page_chunks(
                (raw_text or "").strip(),
                limit,
                overlap_budget,
                heading_stack,
                context_header,
                text_splitter,
            ):
                ordinal = len(result)
                cid = (
                    "chunk_"
                    + hashlib.sha256(f"{doc_id}:{version}:{ordinal}".encode()).hexdigest()[:24]
                )
                result.append(ChunkSpec(chunk_id=cid, ordinal=ordinal, page=page, text=text))
        return result
