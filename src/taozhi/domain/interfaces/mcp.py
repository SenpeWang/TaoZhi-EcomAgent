"""MCP 客户端契约与注册表：领域端口定义，组合根注入，应用层读取。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MCPClient(Protocol):
    """MCP 工具列表与调用端口。"""

    def list_tool_specs(self, allowed_tools: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """返回允许调用的工具规格。"""
        ...

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        remaining_seconds: float | None = None,
        cancel_event: Any = None,
        preview_chars: int = 3200,
    ) -> Any:
        """执行工具并返回归一化结果。"""
        ...


_client: MCPClient | None = None


def configure_mcp_client(client: MCPClient) -> None:
    """由组合根注入 MCP 客户端。"""
    global _client
    _client = client


def get_mcp_client() -> MCPClient:
    """返回已配置的 MCP 客户端。"""
    if _client is None:
        raise RuntimeError("MCP client 未配置；请在组合根调用 configure_mcp_client")
    return _client
