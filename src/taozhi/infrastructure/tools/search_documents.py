"""只读企业文档检索工具：按关键词返回当前 50 份 PDF 的可核对片段。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pymupdf

from taozhi.config import PROJECT_ROOT

ROOT = PROJECT_ROOT
DOCUMENTS = ROOT / "data" / "documents"
MANIFEST = DOCUMENTS / "manifest.json"
_CACHE: dict[str, str] = {}
_CACHE_AT = 0.0


def _load_documents() -> list[dict]:
    """读取文档清单并校验路径。"""
    payload = json.loads(MANIFEST.read_text(encoding="utf-8"))
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("文档清单为空")
    return files


def _document_text(item: dict) -> str:
    """按文档路径提取可搜索正文，失败时返回空串。"""
    path = ROOT / "data" / item["file"]
    if not path.is_file():
        return ""
    with pymupdf.open(path) as pdf:
        return "\n".join(page.get_text("text") for page in pdf)


def _refresh_cache() -> None:
    """按清单指纹刷新文本缓存。"""
    global _CACHE, _CACHE_AT
    if _CACHE_AT and time.time() - _CACHE_AT < 300:
        return
    _CACHE = {item["doc_id"]: _document_text(item) for item in _load_documents()}
    _CACHE_AT = time.time()


def _snippet(text: str, query: str, size: int = 220) -> str:
    """返回关键词附近的可核对片段。"""
    flat = re.sub(r"\s+", " ", text).strip()
    needle = re.sub(r"\s+", " ", query).strip()
    index = flat.casefold().find(needle.casefold()) if needle else -1
    if index < 0:
        return flat[:size]
    start = max(0, index - size // 2)
    return flat[start:start + size]


def search_documents(query: str, limit: int = 5, timeout: float = 10.0) -> list[dict]:
    """检索当前文档语料，返回文档编号、标题、密级与原文片段。

    Args:
        query: 文档标题、编号或正文关键词。
        limit: 返回条数上限。
        timeout: 保留参数；本地只读检索受调用方超时约束。

    Returns:
        按匹配度排序的文档片段；没有匹配时返回空列表。
    """
    del timeout
    _refresh_cache()
    needle = query.strip().casefold()
    if not needle:
        return []
    scored = []
    for item in _load_documents():
        doc_id = item["doc_id"]
        text = _CACHE.get(doc_id, "")
        haystack = f"{item['code']} {item['title']}\n{text}".casefold()
        score = 0
        if needle == str(item["code"]).casefold() or needle == doc_id.casefold():
            score += 100
        if needle in str(item["title"]).casefold():
            score += 20
        if needle in haystack:
            score += 5
        for token in re.split(r"\s+", needle):
            if token and token in haystack:
                score += 1
        if score:
            scored.append((score, item, text))
    scored.sort(key=lambda row: (-row[0], row[1]["doc_id"]))
    results = []
    for _, item, text in scored[:max(1, min(int(limit), 20))]:
        results.append({
            "doc_id": item["doc_id"],
            "code": item["code"],
            "title": item["title"],
            "level": item["level"],
            "snippet": _snippet(text, query),
            "source": "local-document",
        })
    return results