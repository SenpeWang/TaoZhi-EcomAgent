"""公开 MCP 检索服务客户端：以会话复用的 Streamable HTTP 调用远端工具。"""

from __future__ import annotations

import json
import re
import threading
from typing import Any
from urllib.parse import urlsplit

import httpx

from taozhi.config import resolve_setting
from taozhi.infrastructure.observability.tracing import record_diagnostic
from taozhi.infrastructure.tools.outcome import ToolCancelled

_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}
_RESULT_PATTERN = re.compile(
    r"^Title:\s*(?P<title>.+?)\nURL:\s*(?P<url>\S+)\n"
    r"(?:Published:[^\n]*\n)?(?:Author:[^\n]*\n)?"
    r"(?:Highlights:\n)?(?P<body>.*?)(?=^Title:|\Z)",
    re.MULTILINE | re.DOTALL,
)
_MAX_SNIPPET = 600
_REAL_HTTPX_CLIENT = httpx.Client
_SESSION_LOCK = threading.Lock()
_SESSIONS: dict[str, tuple[httpx.Client, str | None]] = {}


def reset_remote_mcp_sessions() -> None:
    """关闭并清空所有缓存的远端 MCP 会话。"""
    with _SESSION_LOCK:
        for client, _ in _SESSIONS.values():
            try:
                client.close()
            except Exception:
                pass
        _SESSIONS.clear()


def endpoint() -> str:
    """读取远端 MCP 检索服务地址（未配置或协议非法时返回空串）。"""
    raw = str(resolve_setting("mcp_search_url", "ECOM_MCP_SEARCH_URL") or "").strip()
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return ""
    return raw


def _decode(resp: httpx.Response) -> dict[str, Any]:
    """解析 JSON 或 SSE 形式的 JSON-RPC 响应。"""
    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        payloads = [line[5:].strip() for line in resp.text.splitlines() if line.startswith("data:")]
        if not payloads:
            return {}
        return json.loads(payloads[-1])
    try:
        return resp.json()
    except (ValueError, json.JSONDecodeError):
        return {}


def _rpc(
    client: httpx.Client,
    url: str,
    method: str,
    params: dict[str, Any],
    session: str | None,
    rid: int,
) -> dict[str, Any]:
    """向远端 MCP 服务发送一次 JSON-RPC 请求。"""
    headers = dict(_HEADERS)
    if session:
        headers["Mcp-Session-Id"] = session
    resp = client.post(
        url, json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, headers=headers
    )
    resp.raise_for_status()
    return _decode(resp)


def _open(client: httpx.Client, url: str) -> str | None:
    """完成 MCP 初始化并返回会话标识。"""
    headers = dict(_HEADERS)
    resp = client.post(
        url,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "taozhi-agent", "version": "1.0"},
            },
        },
        headers=headers,
    )
    resp.raise_for_status()
    session = resp.headers.get("mcp-session-id")
    notify_headers = dict(_HEADERS)
    if session:
        notify_headers["Mcp-Session-Id"] = session
    notification = client.post(
        url,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=notify_headers,
    )
    notification.raise_for_status()
    return session


def _call_tool(url: str, tool: str, arguments: dict[str, Any], timeout: float) -> list[str]:
    """复用持久 HTTP 客户端与 MCP 会话调用远端工具；会话失效时自动重建。"""
    if httpx.Client is not _REAL_HTTPX_CLIENT:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            session = _open(client, url)
            body = _rpc(
                client, url, "tools/call", {"name": tool, "arguments": arguments}, session, 2
            )
    else:
        with _SESSION_LOCK:
            cached = _SESSIONS.get(url)
        if cached is not None:
            client, session = cached
            try:
                body = _rpc(
                    client, url, "tools/call", {"name": tool, "arguments": arguments}, session, 2
                )
            except Exception:
                with _SESSION_LOCK:
                    old = _SESSIONS.pop(url, None)
                if old is not None:
                    try:
                        old[0].close()
                    except Exception:
                        pass
                client = httpx.Client(timeout=timeout, follow_redirects=True)
                session = _open(client, url)
                with _SESSION_LOCK:
                    _SESSIONS[url] = (client, session)
                body = _rpc(
                    client, url, "tools/call", {"name": tool, "arguments": arguments}, session, 2
                )
        else:
            client = httpx.Client(timeout=timeout, follow_redirects=True)
            session = _open(client, url)
            with _SESSION_LOCK:
                _SESSIONS[url] = (client, session)
            body = _rpc(
                client, url, "tools/call", {"name": tool, "arguments": arguments}, session, 2
            )

    if body.get("error"):
        record_diagnostic("tool.mcp_rpc_error", "fallback", None, publish_now=False)
        return []
    result = body.get("result") or {}
    if result.get("isError"):
        record_diagnostic("tool.mcp_tool_error", "fallback", None, publish_now=False)
        return []
    blocks = result.get("content") or []
    return [
        block.get("text", "") for block in blocks if isinstance(block, dict) and block.get("text")
    ]


def parse_items(text: str, limit: int, source: str) -> list[dict[str, Any]]:
    """把远端检索返回的 markdown 结果解析为结构化条目。"""
    items: list[dict[str, Any]] = []
    for match in _RESULT_PATTERN.finditer(text or ""):
        title = match.group("title").strip()
        url = match.group("url").strip()
        body = re.sub(r"\s+", " ", match.group("body")).strip()
        if not title or not re.match(r"^https?://[^\s]+$", url, re.IGNORECASE):
            continue
        items.append(
            {
                "title": title,
                "snippet": body[:_MAX_SNIPPET],
                "url": url,
                "source": source,
            }
        )
        if len(items) >= limit:
            break
    return items


def search_web_via_mcp(
    query: str, *, limit: int = 10, timeout: float = 25.0
) -> list[dict[str, Any]]:
    """通过公开 MCP 服务执行网页检索。"""
    url = endpoint()
    if not url:
        return []
    try:
        texts = _call_tool(url, "web_search_exa", {"query": query, "numResults": limit}, timeout)
    except ToolCancelled:
        raise
    except Exception as exc:
        record_diagnostic("tool.mcp_search", "fallback", exc, publish_now=False)
        return []
    if not texts:
        record_diagnostic("tool.mcp_search", "fallback", None, publish_now=False)
        return []
    return parse_items(texts[0], limit, "exa-mcp")


def fetch_page_via_mcp(url: str, *, timeout: float = 25.0) -> str:
    """通过公开 MCP 服务抓取网页正文。"""
    service = endpoint()
    if not service:
        return ""
    try:
        texts = _call_tool(service, "web_fetch_exa", {"urls": [url]}, timeout)
    except ToolCancelled:
        raise
    except Exception as exc:
        record_diagnostic("tool.mcp_fetch", "fallback", exc, publish_now=False)
        return ""
    return texts[0] if texts else ""
