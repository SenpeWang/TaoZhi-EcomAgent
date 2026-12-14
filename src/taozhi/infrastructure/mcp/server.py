"""提供调研 Agent 的 MCP 工具发现与调用（单一注册源 + 结构化错误信封）。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import ValidationError

from taozhi.domain.errors import Denied
from taozhi.domain.trace_diagnostic import CATALOG
from taozhi.infrastructure.observability.tracing import record_diagnostic
from taozhi.infrastructure.tools.outcome import ToolInvocationError

from .protocol import McpCallToolResult, McpContentItem, McpToolAnnotations, McpToolDefinition
from .registry import BUILTIN_TOOLS, RegisteredTool, get_registered_tool
from .schema import apply_defaults, validate_arguments


class EcommerceMcpServer:
    """电商与市场情报类 MCP 服务端（支持 tools/list 与 tools/call）。"""

    def __init__(self) -> None:
        self._tools: dict[str, McpToolDefinition] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._registered: dict[str, RegisteredTool] = {}
        self._register_default_tools()

    def _register_default_tools(self) -> None:
        """从单一声明式注册表加载全部内置工具。"""
        for entry in BUILTIN_TOOLS:
            self._registered[entry.name] = entry
            self.register_tool(
                McpToolDefinition(
                    name=entry.name,
                    description=entry.description,
                    inputSchema=entry.input_schema(),
                    outputSchema=entry.output_schema,
                    annotations=McpToolAnnotations(**entry.annotations()),
                ),
                handler=self._make_handler(entry),
            )

    @staticmethod
    def _make_handler(entry: RegisteredTool) -> Callable[[dict[str, Any]], Any]:
        """构造参数透传调用器。"""

        def _invoke(arguments: dict[str, Any]) -> Any:
            """调用强类型工具实现函数。"""
            return entry.handler(**arguments)

        return _invoke

    def register_tool(
        self, definition: McpToolDefinition, handler: Callable[[dict[str, Any]], Any]
    ) -> None:
        """注册一个新的 MCP 工具定义与处理函数。"""
        self._tools[definition.name] = definition
        self._handlers[definition.name] = handler

    def list_tools(self) -> list[McpToolDefinition]:
        """符合 MCP tools/list 协议接口规范。"""
        return list(self._tools.values())

    @staticmethod
    def _error_envelope(
        *,
        code: str,
        category: str,
        retryable: bool,
        message: str,
    ) -> McpCallToolResult:
        """生成结构化 MCP 错误信封，消除下游文本猜错误类型。"""
        payload = json.dumps(
            {
                "error_code": code,
                "error_category": category,
                "retryable": retryable,
                "message": message,
            },
            ensure_ascii=False,
        )
        return McpCallToolResult(
            content=[McpContentItem(type="text", text=payload)],
            isError=True,
        )

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> McpCallToolResult:
        """符合 MCP tools/call 协议接口规范。"""
        if name not in self._handlers:
            return self._error_envelope(
                code="tool.not_found",
                category="validation",
                retryable=False,
                message=f"Error: Tool '{name}' not found on MCP server.",
            )

        try:
            definition = self._tools[name]
            registered = self._registered.get(name) or get_registered_tool(name)
            if registered is not None and name in self._registered:
                validated = registered.input_model.model_validate(dict(arguments or {}))
                call_arguments = validated.model_dump()
            else:
                call_arguments = apply_defaults(definition.inputSchema, arguments)
                validate_arguments(definition.inputSchema, call_arguments)

            raw_output = self._handlers[name](call_arguments)
            if isinstance(raw_output, (dict, list)):
                text_payload = json.dumps(raw_output, ensure_ascii=False, indent=2)
            else:
                text_payload = str(raw_output)

            return McpCallToolResult(
                content=[McpContentItem(type="text", text=text_payload)],
                isError=False,
            )
        except Denied as exc:
            record_diagnostic("permission.denied", "failed", exc)
            return self._error_envelope(
                code=exc.code or "permission.denied",
                category="auth_denied",
                retryable=False,
                message=exc.message,
            )
        except ValidationError as exc:
            err = exc.errors()[0]
            loc = ".".join(str(part) for part in err.get("loc") or ())
            detail = f"{loc}: {err.get('msg', '')}".strip(": ")
            record_diagnostic("tool.invalid_arguments", "failed", exc)
            return self._error_envelope(
                code="tool.invalid_arguments",
                category="validation",
                retryable=False,
                message=f"{CATALOG['tool.invalid_arguments'][1]}：{detail}",
            )
        except Exception as exc:
            timed_out = isinstance(
                exc, (TimeoutError, httpx.TimeoutException, subprocess.TimeoutExpired)
            )
            if isinstance(exc, ToolInvocationError):
                code = exc.code
                category = exc.category
                retryable = exc.retryable
            elif isinstance(exc, ValueError):
                code = "tool.invalid_arguments"
                category = "validation"
                retryable = False
            elif timed_out:
                code = "tool.timeout"
                category = "timeout"
                retryable = True
            else:
                code = "tool.error"
                category = "internal"
                retryable = False
            record_diagnostic(code, "failed", exc)
            base_msg = CATALOG[code][1] if code in CATALOG else code
            message = f"{base_msg}：{exc}" if code == "tool.invalid_arguments" else base_msg
            return self._error_envelope(
                code=code,
                category=category,
                retryable=retryable,
                message=message,
            )


default_mcp_server = EcommerceMcpServer()
