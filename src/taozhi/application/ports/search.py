"""搜索应用端口：统一超时与错误契约。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class SearchError(Exception):
    """搜索端口错误基类。"""


class SearchUnavailable(SearchError):
    """全部搜索通道不可用。"""


class SearchTimeout(SearchError):
    """搜索在总 deadline 内未完成。"""


@dataclass(frozen=True)
class SearchResult:
    """一条网页搜索结果。"""

    title: str
    url: str
    snippet: str
    source: str


@runtime_checkable
class WebSearchProvider(Protocol):
    """网页搜索通道；各自只在给定剩余预算内执行。"""

    def search(self, query: str, limit: int, timeout: float) -> list[SearchResult]:
        """执行搜索；超时抛 SearchTimeout，不可用抛 SearchUnavailable。"""
        ...


@runtime_checkable
class WebFetchProvider(Protocol):
    """网页正文抓取通道。"""

    def fetch(self, url: str, timeout: float) -> str:
        """抓取正文；失败抛 SearchError 子类。"""
        ...