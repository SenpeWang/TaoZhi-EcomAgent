"""PromptPlan 的静态前缀与工具目录契约测试。"""
from __future__ import annotations

from taozhi.domain.prompt_harness import ToolSpec, build_prompt_plan


def _tool(name: str) -> ToolSpec:
    """构造带稳定 schema 的工具描述。"""
    return ToolSpec(name=name, description=f"{name} 描述", input_schema={"type": "object", "properties": {}})


def test_prefix_is_stable_when_user_changes() -> None:
    """动态 user 变化不得改变静态前缀摘要。"""
    first = build_prompt_plan(
        system="你是调研智能体。",
        tools=(_tool("search_web"), _tool("search_documents")),
        schema_text='{"type":"object"}',
        user="问题 A；观测 A",
    )
    second = build_prompt_plan(
        system="你是调研智能体。",
        tools=(_tool("search_web"), _tool("search_documents")),
        schema_text='{"type":"object"}',
        user="问题 B；观测 B；时间 2026-12-08",
    )
    assert first.user != second.user
    assert first.prefix_sha256 == second.prefix_sha256


def test_tools_are_sorted_and_canonical() -> None:
    """工具必须按 name 排序且使用 canonical JSON。"""
    plan = build_prompt_plan(
        system="system",
        tools=(_tool("z_tool"), _tool("a_tool")),
        schema_text="schema",
        user="user",
    )
    assert [tool.name for tool in plan.tools] == ["a_tool", "z_tool"]
    canonical = plan.system_content()
    assert canonical.index("a_tool") < canonical.index("z_tool")
    assert '"input_schema":{"properties":{},"type":"object"}' in canonical


def test_system_never_contains_dynamic_user() -> None:
    """system 内容只包含静态段，动态 user 不得混入。"""
    plan = build_prompt_plan(
        system="静态角色",
        tools=(),
        schema_text="静态 schema",
        user="动态问题",
    )
    assert "动态问题" not in plan.system_content()
    assert "静态角色" in plan.system_content()
    assert "静态 schema" in plan.system_content()


def test_empty_tools_and_schema_are_stable() -> None:
    """无工具、无 schema 时前缀仍应稳定且可复现。"""
    first = build_prompt_plan(system="s", tools=(), schema_text="", user="u1")
    second = build_prompt_plan(system="s", tools=(), schema_text="", user="u2")
    assert first.prefix_sha256 == second.prefix_sha256
    assert first.system_content() == "s"