"""管理单次调研的子任务工作区、工具结果校验与事实存储。"""
from __future__ import annotations

from taozhi.domain import telemetry

from typing import Any

from taozhi.application.agent.workspace import AgentWorkspace
from taozhi.application.agent.protocol import WorkspaceMode
from taozhi.domain.interfaces.memory import MemoryStore


class AgentSession:
    """单次多智能体调研执行的统一会话组合根（Composition Root）。"""

    def __init__(
        self,
        *,
        conversation_id: str,
        tenant_id: str = "default",
        memory: MemoryStore,
    ) -> None:
        """初始化智能体会话上下文。

        Args:
            conversation_id: 所属对话或调研任务标识。
            tenant_id: 物理隔离的租户标识。
            memory: 组合根注入的租户隔离长效记忆库。
        """
        self.conversation_id = conversation_id or "default"
        self.tenant_id = str(tenant_id or "default").strip() or "default"
        self._memory = memory

    @property
    def memory(self) -> MemoryStore:
        """返回组合根注入的租户隔离长效记忆库。"""
        return self._memory

    def open_agent_workspace(
        self,
        *,
        role: str,
        workspace_mode: WorkspaceMode = WorkspaceMode.BRANCH,
    ) -> AgentWorkspace:
        """为智能体创建相互隔离的 Scratch 与 Artifacts 工作区。

        Args:
            role: 智能体扮演的角色名称。
            workspace_mode: 工作区隔离级别。

        Returns:
            初始化完毕的 AgentWorkspace 对象。
        """
        return AgentWorkspace(
            parent_id=self.conversation_id,
            role=role,
            workspace_mode=workspace_mode,
        )

    def record_fact(
        self,
        *,
        subject: str,
        predicate: str,
        obj: Any,
        source: str,
        confidence: float = 0.8,
    ) -> None:
        """将校验后的客观事实安全写入租户长效记忆库。

        Args:
            subject: 实体主语（如品类词或型号）。
            predicate: 事实属性或维度标签。
            obj: 结构化或文本事实现值。
            source: 事实来源标识。
            confidence: 置信度分数（0-1）。
        """
        try:
            self.memory.remember_fact(
                subject=subject,
                predicate=predicate,
                object_val=str(obj),
                confidence=confidence,
                source=source,
            )
        except Exception as exc:
            telemetry.record_diagnostic("storage.memory", "skipped", exc)
