"""MCP 客户端运行时配置：组合根构造并注入共享客户端。"""

from __future__ import annotations

from taozhi.domain.interfaces.mcp import configure_mcp_client
from taozhi.infrastructure.mcp.adapter import McpClientAdapter
from taozhi.infrastructure.mcp.server import default_mcp_server


def configure_default_mcp_client() -> None:
    """配置默认 MCP 客户端。"""
    configure_mcp_client(McpClientAdapter(server=default_mcp_server))
