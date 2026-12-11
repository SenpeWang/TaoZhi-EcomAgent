"""MCP 客户端契约与注册表：领域端口定义，组合根注入，应用层读取。"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional, Protocol, Sequence, runtime_checkable


@runtime_checkable
class MCPClient(Protocol):
    """MCP 工具列表与调用端口。"""

    def list_tool_specs(self, allowed_tools: Optional[Sequence[str]] = None) -> list[dict[str, Any]]:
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
_TOOL_PRINCIPAL: ContextVar[Any] = ContextVar("taozhi_tool_principal", default=None)


@contextmanager
def use_tool_principal(principal: Any) -> Iterator[None]:
    """在当前执行上下文绑定受控工具调用主体权限（支持跨线程池继承）。"""
    token = _TOOL_PRINCIPAL.set(principal)
    try:
        yield
    finally:
        _TOOL_PRINCIPAL.reset(token)


def current_tool_principal() -> Any:
    """读取当前上下文绑定的工具调用主体；未绑定时返回 None。"""
    return _TOOL_PRINCIPAL.get()


def configure_mcp_client(client: MCPClient) -> None:
    """由组合根注入 MCP 客户端。"""
    global _client
    _client = client


def get_mcp_client() -> MCPClient:
    """返回已配置的 MCP 客户端。"""
    if _client is None:
        raise RuntimeError("MCP client 未配置；请在组合根调用 configure_mcp_client")
    return _client
