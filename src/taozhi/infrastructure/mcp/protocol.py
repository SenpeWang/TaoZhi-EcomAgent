"""Anthropic Model Context Protocol (MCP) 核心协议数据模型。

遵循 MCP 标准规范（Tools 规范），定义跨模型与跨进程工具调用契约。
严格遵循 Google Python Style 规范。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class McpToolAnnotations(BaseModel):
    """MCP 工具行为语义注解（严格对齐 MCP ToolAnnotations 规范）。"""

    readOnlyHint: bool = Field(default=True, description="工具是否只读且不修改内部或外部状态")
    destructiveHint: bool = Field(
        default=False, description="工具是否可能执行破坏性或不可逆的状态变更"
    )
    idempotentHint: bool = Field(
        default=True, description="相同入参重复调用是否保持等价输出或幂等语义"
    )
    openWorldHint: bool = Field(
        default=False, description="工具是否与外部开放网络或第三方实体的不可控边界交互"
    )


class McpToolDefinition(BaseModel):
    """MCP 工具标准元数据规范。"""

    name: str = Field(..., description="工具唯一标识名称")
    description: str = Field(..., description="工具功能与用途语义说明")
    inputSchema: dict[str, Any] = Field(..., description="符合 JSON Schema 规范的入参定义")
    outputSchema: dict[str, Any] | None = Field(
        default=None,
        description="工具返回文本 JSON 的结构定义：搜索类为数组，抓取与时钟为对象",
    )
    annotations: McpToolAnnotations = Field(
        default_factory=McpToolAnnotations,
        description="MCP 标准行为语义注解",
    )


class McpContentItem(BaseModel):
    """MCP 响应内容项。"""

    type: str = Field("text", description="内容类型，默认为 text")
    text: str = Field(..., description="工具返回的文本内容或序列化载荷")


class McpCallToolResult(BaseModel):
    """MCP 工具调用统一返回结果。"""

    content: list[McpContentItem] = Field(default_factory=list, description="结果内容数组")
    isError: bool = Field(False, description="工具执行是否遭遇异常")
