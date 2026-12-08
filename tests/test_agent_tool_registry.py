"""MCP ToolRegistry 的稳定工具目录与调用契约测试。"""
from __future__ import annotations

from taozhi.application.agent.tool_registry import McpToolRegistry


class _FakeMcp:
    """返回乱序工具目录并记录调用参数。"""

    def __init__(self):
        self.calls = []

    def list_tool_specs(self, allowed_tools=None):
        """返回注册顺序不稳定的工具目录。"""
        return [
            {"name": "z_tool", "description": "z", "inputSchema": {"type": "object"}},
            {"name": "a_tool", "description": "a", "inputSchema": {"type": "object"}},
        ]

    def call_tool(self, name, arguments, *, remaining_seconds=None, cancel_event=None):
        """记录并返回固定结构化结果。"""
        self.calls.append((name, dict(arguments), remaining_seconds))
        return {"status": "ok", "items": [1]}


def test_specs_are_sorted_and_canonical():
    """ToolRegistry 暴露的工具必须按 name 排序。"""
    registry = McpToolRegistry(_FakeMcp())
    tools = registry.specs()
    assert [tool.name for tool in tools] == ["a_tool", "z_tool"]
    assert tools[0].input_schema == {"type": "object"}


def test_call_passes_budget_and_arguments():
    """调用工具时透传参数与剩余预算。"""
    client = _FakeMcp()
    registry = McpToolRegistry(client)
    result = registry.call("a_tool", {"query": "x"}, remaining_seconds=12.5)
    assert result["status"] == "ok"
    assert client.calls == [("a_tool", {"query": "x"}, 12.5)]