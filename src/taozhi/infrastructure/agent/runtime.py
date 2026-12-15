"""Agent 运行核适配器实现与组合根注册入口。"""

from __future__ import annotations

from pathlib import Path

from taozhi.domain.agent.contracts import WorkspaceMode
from taozhi.domain.interfaces.agent_runtime import (
    AgentHarnessPort,
    AgentRuntime,
    AgentSessionPort,
    AgentWorkspacePort,
    ToolLedgerPort,
    configure_agent_runtime,
)
from taozhi.domain.interfaces.memory import get_conversation_memory

from .harness import AgentHarness, ToolLedger
from .session import AgentSession
from .workspace import AgentWorkspace


class DefaultAgentRuntime(AgentRuntime):
    """基于 infrastructure/agent 的 AgentRuntime 默认基础设施实现。"""

    def create_ledger(self) -> ToolLedgerPort:
        """构造工具账本实例。"""
        return ToolLedger()

    def create_harness(self, *, ledger: ToolLedgerPort | None = None) -> AgentHarnessPort:
        """构造挂载账本的 Agent 执行挂架。"""
        return AgentHarness(ledger=ledger)

    def create_workspace(
        self,
        conversation_id: str | None = None,
        parent_id: str | None = None,
        role: str = "Assistant",
        depth: int = 1,
        workspace_mode: WorkspaceMode = WorkspaceMode.BRANCH,
        root_dir: Path | None = None,
    ) -> AgentWorkspacePort:
        """构造隔离执行工作区。"""
        return AgentWorkspace(
            conversation_id=conversation_id,
            parent_id=parent_id,
            role=role,
            depth=depth,
            workspace_mode=workspace_mode,
            root_dir=root_dir,
        )

    def create_session(
        self, *, conversation_id: str, tenant_id: str = "default"
    ) -> AgentSessionPort:
        """按租户与会话标识创建智能体会话。"""
        return AgentSession(
            conversation_id=conversation_id,
            tenant_id=tenant_id,
            memory=get_conversation_memory().store(tenant_id=tenant_id),
        )


def configure_default_agent_runtime() -> None:
    """在组合根把默认 Agent 运行核注入领域端口。"""
    configure_agent_runtime(DefaultAgentRuntime())
