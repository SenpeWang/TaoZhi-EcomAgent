"""Agent 运行核基础设施端口：应用层通过本接口使用 Turn 循环、账本、工作区与会话。"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from taozhi.domain.agent.contracts import (
    AgentResult,
    AgentTool,
    ArtifactMetadata,
    BeforeTurnHook,
    ToolExecution,
    TurnContextBuilder,
    UnknownToolHandler,
    WorkspaceMode,
)
from taozhi.domain.ai.provider import AgentModelSession
from taozhi.domain.tool_result import ToolOutcome


@runtime_checkable
class ToolLedgerPort(Protocol):
    """一次 Agent 运行的工具账本与客观缺口清单契约。"""

    executions: list[ToolExecution]
    gaps: list[str]

    def record_outcome(
        self,
        outcome: ToolOutcome,
        parameters: Mapping[str, Any],
        *,
        summary: str = "",
        dispatched: bool | None = None,
    ) -> ToolExecution:
        """登记一次 MCP 工具回执。"""
        ...

    def record(self, execution: ToolExecution) -> ToolExecution:
        """登记一次已构造的执行结果。"""
        ...

    def note_gap(self, text: str) -> None:
        """登记一条客观缺口说明。"""
        ...

    def counts(self) -> dict[str, int]:
        """按工具名统计调用次数。"""
        ...


@runtime_checkable
class AgentHarnessPort(Protocol):
    """统一原生工具调用执行入口契约。"""

    ledger: ToolLedgerPort

    def run(
        self,
        *,
        session: AgentModelSession,
        tools: tuple[AgentTool, ...],
        prompt: str,
        max_turns: int,
        system_prompt: str = "",
        turn_context: TurnContextBuilder | None = None,
        before_turn: BeforeTurnHook | None = None,
        on_unknown_tool: UnknownToolHandler | None = None,
    ) -> AgentResult:
        """按统一配置运行一次业务 Agent。"""
        ...


@runtime_checkable
class AgentWorkspacePort(Protocol):
    """智能体隔离工作区契约。"""

    conversation_id: str
    base_dir: Path
    scratch_dir: Path
    artifacts_dir: Path
    workspace_dir: Path | None

    def write_scratch(self, filename: str, content: str) -> Path:
        """写入暂存原始数据。"""
        ...

    def write_artifact(
        self,
        filename: str,
        content: str,
        metadata: ArtifactMetadata | None = None,
    ) -> Path:
        """写入正式交付工件。"""
        ...

    def get_scratch_files(self) -> list[str]:
        """返回暂存区文件绝对路径列表。"""
        ...

    def get_artifacts(self) -> list[str]:
        """返回交付区工件绝对路径列表。"""
        ...

    def cleanup(self) -> None:
        """清理暂存工作区并保留正式交付件。"""
        ...


@runtime_checkable
class AgentSessionPort(Protocol):
    """智能体会话的最小应用契约。"""

    def open_agent_workspace(
        self, *, role: str, workspace_mode: WorkspaceMode = WorkspaceMode.BRANCH
    ) -> AgentWorkspacePort:
        """创建角色工作区。"""
        ...

    def record_fact(
        self, *, subject: str, predicate: str, obj: Any, source: str, confidence: float = 0.8
    ) -> None:
        """写入已核验事实。"""
        ...


@runtime_checkable
class AgentRuntime(Protocol):
    """Agent 运行核基础设施工厂端口。"""

    def create_ledger(self) -> ToolLedgerPort:
        """构造工具账本实例。"""
        ...

    def create_harness(self, *, ledger: ToolLedgerPort | None = None) -> AgentHarnessPort:
        """构造挂载账本的 Agent 执行挂架。"""
        ...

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
        ...

    def create_session(
        self, *, conversation_id: str, tenant_id: str = "default"
    ) -> AgentSessionPort:
        """按租户与会话标识创建智能体会话。"""
        ...


@runtime_checkable
class ResearchContextCompressor(Protocol):
    """调研 Lead 决策上下文压缩策略端口。"""

    def compress(
        self,
        active_evidence: list[Any],
        *,
        working_block: str,
        memory_block: str,
        settings: Any,
        hooks: Any,
        profile: Any,
    ) -> tuple[Any, dict[str, int], str]:
        """按上下文预算压缩证据，返回压缩结果、分节用量与压缩说明。"""
        ...


@runtime_checkable
class EvidenceProjector(Protocol):
    """调研黑板证据与审计跃迁投影策略端口。"""

    def build_evidence(
        self,
        *,
        evidence_id: str,
        agent_id: str,
        role: str,
        channel: str,
        goal: str,
        status: str,
        summary: str,
        ledger: ToolLedgerPort,
        elapsed: float,
        key_metrics: Iterable[str] = (),
        platform_items: Mapping[str, list[dict[str, Any]]] | None = None,
        time_references: Iterable[str] = (),
    ) -> dict[str, Any]:
        """构建可回写黑板的证据包。"""
        ...

    def build_transition(
        self,
        *,
        agent_id: str,
        role: str,
        task_id: str,
        agent_type: str,
        state_from: str,
        state_to: str,
        decision_reason: str,
        ledger: ToolLedgerPort,
        elapsed: float,
        scratch_files: Iterable[str] = (),
    ) -> dict[str, Any]:
        """构建 Agent 生命周期审计跃迁记录。"""
        ...


@runtime_checkable
class ReportSynthesizer(Protocol):
    """终审研报结构化载荷构建与降级渲染策略端口。"""

    def build_evidence_payload(self, active_ev: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """将有效黑板证据整理为终审合成所需的结构化输入载荷。"""
        ...

    def render_fallback_report(
        self,
        keyword: str,
        evidence: list[dict[str, Any]],
        error_type: str,
    ) -> Iterator[str]:
        """在模型异常时按实测证据流式生成降级结构化研报。"""
        ...


@dataclass(frozen=True)
class ResearchStrategies:
    """调研多智能体可插拔策略集合。"""

    compressor: ResearchContextCompressor | None = None
    projector: EvidenceProjector | None = None
    synthesizer: ReportSynthesizer | None = None


_agent_runtime: AgentRuntime | None = None
_research_strategies: ResearchStrategies = ResearchStrategies()


def configure_research_strategies(strategies: ResearchStrategies) -> None:
    """注入自定义调研压缩、证据投影与研报合成策略。"""
    global _research_strategies
    _research_strategies = strategies


def get_research_strategies() -> ResearchStrategies:
    """返回当前生效的调研可插拔策略集合。"""
    return _research_strategies


def configure_agent_runtime(runtime: AgentRuntime) -> None:
    """由组合根注入 Agent 运行核实现。"""
    global _agent_runtime
    _agent_runtime = runtime


def get_agent_runtime() -> AgentRuntime:
    """返回已装配的 Agent 运行核工厂。"""
    if _agent_runtime is None:
        raise RuntimeError("AgentRuntime 未配置；请在组合根注入")
    return _agent_runtime
