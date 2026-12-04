"""MCP 工具客户端应用契约。"""
from __future__ import annotations

from typing import Any, Optional, Protocol, Sequence, runtime_checkable


@runtime_checkable
class MCPClient(Protocol):
    """MCP 工具列表与调用端口。"""

    def list_tool_specs(self, allowed_tools: Optional[Sequence[str]] = None) -> list[dict[str, Any]]:
        """返回允许调用的工具规格。"""
        ...

    def call_tool(self, tool_name: str, arguments: dict[str, Any], *,
                  remaining_seconds: float | None = None, cancel_event: Any = None,
                  preview_chars: int = 3200) -> Any:
        """执行工具并返回归一化结果。"""
        ...
