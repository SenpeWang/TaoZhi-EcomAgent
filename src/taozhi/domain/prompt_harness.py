"""PromptPlan：静态前缀与动态尾部的唯一组装契约。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence
import hashlib
import json


@dataclass(frozen=True)
class ToolSpec:
    """稳定的工具定义，用于构造可缓存的前缀。"""

    name: str
    description: str
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        """返回 canonical 序列化所需的工具字典。"""
        payload: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "input_schema": dict(self.input_schema),
        }
        if self.output_schema is not None:
            payload["output_schema"] = dict(self.output_schema)
        return payload


@dataclass(frozen=True)
class PromptPlan:
    """一次模型调用的静态前缀 + 动态 user。"""

    system: str
    tools: tuple[ToolSpec, ...]
    schema_text: str
    user: str
    prefix_sha256: str

    def canonical_tools(self) -> str:
        """返回按 name 排序、键排序的 canonical 工具 JSON。"""
        return json.dumps(
            [tool.as_dict() for tool in self.tools],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def system_content(self, *, include_schema: bool = True) -> str:
        """返回真正发送给模型的静态 system 内容。"""
        parts = [self.system]
        if self.tools:
            parts.append("## Tools\n" + self.canonical_tools())
        if include_schema and self.schema_text:
            parts.append("## Output Schema\n" + self.schema_text)
        return "\n\n".join(parts)

    def messages(self) -> list[dict[str, str]]:
        """转换为 system 在前的消息列表。"""
        return [
            {"role": "system", "content": self.system_content()},
            {"role": "user", "content": self.user},
        ]


def build_prompt_plan(
    *,
    system: str,
    tools: Sequence[ToolSpec] = (),
    schema_text: str = "",
    user: str,
) -> PromptPlan:
    """构造静态前缀稳定、动态内容只在尾部的 PromptPlan。"""
    ordered = tuple(sorted(tools, key=lambda item: item.name))
    plan = PromptPlan(
        system=system,
        tools=ordered,
        schema_text=schema_text,
        user=user,
        prefix_sha256="",
    )
    prefix = hashlib.sha256(plan.system_content().encode("utf-8")).hexdigest()
    return PromptPlan(
        system=plan.system,
        tools=plan.tools,
        schema_text=plan.schema_text,
        user=plan.user,
        prefix_sha256=prefix,
    )


__all__ = ["PromptPlan", "ToolSpec", "build_prompt_plan"]