"""结构化工具输出安全截断器。

提供行限制与字节限制竞争截断机制，优先保障换行行边界完整性；
当单行正文自身超过字节上限时自动退化为 UTF-8 安全字节截断，避免返回空串。
严格遵循 Google Python Style 规范。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

DEFAULT_MAX_LINES = 2000
DEFAULT_MAX_BYTES = 50 * 1024
_TRUNCATED_NOTICE = "\n...[已按字节上限安全截断]"


@dataclass
class TruncationResult:
    """截断结果数据结构。"""

    content: str
    truncated: bool
    truncated_by: Optional[str]
    total_lines: int
    total_bytes: int
    output_lines: int
    output_bytes: int
    max_lines: int
    max_bytes: int


def _utf8_safe_slice(raw_bytes: bytes, max_bytes: int, *, from_tail: bool) -> str:
    """在字节上限内按 UTF-8 字符边界安全截取文本，绝不生成破损字符或空串。"""
    if max_bytes <= 0 or not raw_bytes:
        return ""
    notice_bytes = len(_TRUNCATED_NOTICE.encode("utf-8"))
    budget = max(1, max_bytes - notice_bytes) if max_bytes > notice_bytes + 16 else max_bytes
    sliced = raw_bytes[-budget:] if from_tail else raw_bytes[:budget]
    text = sliced.decode("utf-8", errors="ignore")
    if not text:
        text = raw_bytes[: max(4, min(len(raw_bytes), max_bytes))].decode("utf-8", errors="ignore")
    if max_bytes > notice_bytes + 16 and text:
        return (f"{_TRUNCATED_NOTICE.lstrip()}\n{text}" if from_tail else f"{text}{_TRUNCATED_NOTICE}")
    return text


def truncate_text(
    content: str,
    max_lines: int = DEFAULT_MAX_LINES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    from_tail: bool = False,
) -> TruncationResult:
    """按行数与字节数双重阈值对文本进行安全截断。"""
    raw_bytes = content.encode("utf-8")
    total_bytes = len(raw_bytes)
    lines = content.splitlines(keepends=True)
    total_lines = len(lines)

    if total_lines <= max_lines and total_bytes <= max_bytes:
        return TruncationResult(
            content=content,
            truncated=False,
            truncated_by=None,
            total_lines=total_lines,
            total_bytes=total_bytes,
            output_lines=total_lines,
            output_bytes=total_bytes,
            max_lines=max_lines,
            max_bytes=max_bytes,
        )

    selected_lines: list[str] = []
    current_bytes = 0
    truncated_by: str = "lines"

    candidate_lines = list(reversed(lines)) if from_tail else lines

    for idx, line in enumerate(candidate_lines):
        line_bytes = len(line.encode("utf-8"))
        if idx >= max_lines:
            truncated_by = "lines"
            break
        if current_bytes + line_bytes > max_bytes:
            truncated_by = "bytes"
            break
        selected_lines.append(line)
        current_bytes += line_bytes

    if not selected_lines and total_bytes > 0 and max_bytes > 0 and max_lines > 0:
        result_text = _utf8_safe_slice(raw_bytes, max_bytes, from_tail=from_tail)
        output_lines = len(result_text.splitlines())
        truncated_by = "bytes"
    else:
        if from_tail:
            selected_lines.reverse()
        result_text = "".join(selected_lines)
        output_lines = len(selected_lines)

    return TruncationResult(
        content=result_text,
        truncated=True,
        truncated_by=truncated_by,
        total_lines=total_lines,
        total_bytes=total_bytes,
        output_lines=output_lines,
        output_bytes=len(result_text.encode("utf-8")),
        max_lines=max_lines,
        max_bytes=max_bytes,
    )
