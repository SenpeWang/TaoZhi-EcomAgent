"""Markdown 原件上传、解析与按原格式展示的契约测试。"""
from __future__ import annotations

import pytest

from taozhi.domain.errors import Denied
from taozhi.infrastructure.knowledge.ingest import parse, validate_upload


def test_markdown_upload_and_parse() -> None:
    """Markdown 原件按 UTF-8 保存正文，并作为单页文档解析。"""
    data = "# 退款政策\n\n签收后 7 天内可无理由退货。\n".encode("utf-8")
    mime = validate_upload("退款政策.md", data)
    assert mime == "text/markdown"
    body, pages = parse(data, mime)
    assert body.startswith("# 退款政策")
    assert pages == [(0, body)]


def test_markdown_upload_requires_utf8() -> None:
    """非法 UTF-8 的 Markdown 原件必须被拒绝。"""
    with pytest.raises(Denied):
        validate_upload("坏文件.md", b"\xff\xfe\x00")


def test_markdown_upload_keeps_size_limit() -> None:
    """Markdown 原件同样受上传大小限制。"""
    with pytest.raises(Denied):
        validate_upload("超大.md", b"a" * (20 * 1024 * 1024 + 1))