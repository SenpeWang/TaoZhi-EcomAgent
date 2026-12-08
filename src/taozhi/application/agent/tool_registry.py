"""MCP 工具适配为 Agent Harness 的稳定 ToolRegistry。"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from taozhi.domain.prompt_harness import ToolSpec


class McpToolRegistry:
    """把 MCP tools/list 与 tools/call 适配为 Harness 工具契约。"""

    def __init__(self, client: Any, allowed_tools: Sequence[str] | None = None) -> None:
        """保存客户端与允许工具白名单。"""
        self._client = client
        self._allowed = tuple(allowed_tools) if allowed_tools is not None else None

    def specs(self) -> tuple[ToolSpec, ...]:
        """返回按 name 排序的稳定工具目录。"""
        items = self._client.list_tool_specs(self._allowed)
        parsed = [
            ToolSpec(
                name=str(item["name"]),
                description=str(item.get("description") or ""),
                input_schema=dict(item.get("inputSchema") or {}),
                output_schema=(
                    dict(item["outputSchema"]) if item.get("outputSchema") is not None else None
                ),
            )
            for item in items
            if isinstance(item, Mapping) and item.get("name")
        ]
        return tuple(sorted(parsed, key=lambda tool: tool.name))

    def call(
        self,
        name: str,
        arguments: Mapping[str, Any],
        *,
        remaining_seconds: float | None = None,
        cancel_event: Any = None,
    ) -> Any:
        """调用 MCP 工具，预算与取消信号原样透传。"""
        return self._client.call_tool(
            name,
            dict(arguments),
            remaining_seconds=remaining_seconds,
            cancel_event=cancel_event,
        )


__all__ = ["McpToolRegistry"]