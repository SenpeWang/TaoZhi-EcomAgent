"""工作台时间顺序与偏移列表的分页边界。"""

import re
from collections.abc import Sequence
from datetime import datetime
from typing import TypeVar

from taozhi.domain.errors import Denied

_T = TypeVar("_T")


def decode_time_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    """解析「创建时间|标识」格式的分页游标。

    Args:
        cursor: 客户端回传的游标字符串；None 表示首页。

    Returns:
        带时区的创建时间与标识二元组；首页返回 None。

    Raises:
        Denied: 游标格式非法或缺少时区时抛出。
    """
    if cursor is None:
        return None
    timestamp, _, identifier = cursor.partition("|")
    try:
        created_at = datetime.fromisoformat(timestamp)
        if created_at.tzinfo is None or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier):
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise Denied("分页游标无效", "INVALID_CURSOR", 422) from exc
    return created_at, identifier


def decode_offset_cursor(cursor: str | None) -> int:
    """严格解析非负十进制整数偏移游标；空游标返回 0，非法游标返回 422。"""
    if cursor is None or cursor == "":
        return 0
    raw = str(cursor).strip()
    if not raw.isascii() or not raw.isdigit():
        raise Denied("分页游标无效", "INVALID_CURSOR", 422)
    try:
        return int(raw)
    except (ValueError, OverflowError) as exc:
        raise Denied("分页游标无效", "INVALID_CURSOR", 422) from exc


def paginate_rows(
    rows: Sequence[_T], *, cursor: str | None, limit: int
) -> tuple[list[_T], str | None]:
    """按严格校验的整数偏移游标切分内存列表，返回当前页与下一页游标。"""
    offset = decode_offset_cursor(cursor)
    safe_limit = max(1, int(limit))
    page = list(rows[offset : offset + safe_limit])
    next_cursor = str(offset + safe_limit) if offset + safe_limit < len(rows) else None
    return page, next_cursor
