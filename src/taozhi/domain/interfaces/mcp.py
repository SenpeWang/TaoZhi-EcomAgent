"""MCP 客户端注册表：组合根注入，应用层读取。"""
from __future__ import annotations

from typing import Any

_client: Any = None


def configure_mcp_client(client: Any) -> None:
    """由组合根注入 MCP 客户端。"""
    global _client
    _client = client


def get_mcp_client() -> Any:
    """返回已配置的 MCP 客户端。"""
    if _client is None:
        raise RuntimeError("MCP client 未配置；请在组合根调用 configure_mcp_client")
    return _client
