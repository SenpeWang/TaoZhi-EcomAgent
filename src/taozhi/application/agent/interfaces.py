"""调研智能体会话接口：应用层不直接依赖 core.agent 实现。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .context import AgentContext
from .protocol import WorkspaceMode


@runtime_checkable
class AgentSessionPort(Protocol):
    """智能体会话的最小应用契约。"""

    def open_agent_workspace(self, *, role: str, workspace_mode: WorkspaceMode = WorkspaceMode.BRANCH) -> AgentContext:
        """创建角色工作区。"""
        ...

    def after_tool_sanitize(self, raw_preview: str) -> tuple[str, list[str]]: """净化外部工具文本。"""

    def record_fact(self, *, subject: str, predicate: str, obj: Any,
                    source: str, confidence: float = 0.8) -> None:
        """写入已核验事实。"""
        ...


class AgentSessionFactory(Protocol):
    """按任务上下文创建会话。"""

    def create(self, *, conversation_id: str, tenant_id: str = "default") -> AgentSessionPort: """创建会话。"""


_factory: AgentSessionFactory | None = None


def configure_agent_session_factory(factory: AgentSessionFactory) -> None:
    """由组合根注入会话工厂。"""
    global _factory
    _factory = factory


def get_agent_session_factory() -> AgentSessionFactory:
    """返回会话工厂。"""
    if _factory is None:
        raise RuntimeError("AgentSessionFactory 未配置；请在组合根注入")
    return _factory