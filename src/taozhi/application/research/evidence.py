"""调研证据、审计跃迁与 Team 任务板结果的统一构建。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from taozhi.domain.agent.contracts import ToolExecution
from taozhi.domain.interfaces.agent_runtime import ToolLedgerPort, get_research_strategies
from taozhi.domain.research import AgentTransition, EvidenceRecord, ToolAuditRecord

from .strategies import DEFAULT_EVIDENCE_PROJECTOR, project_tool_audit
from .task_board import current_task_board


def active_evidence(state: Mapping[str, Any]) -> list[EvidenceRecord]:
    """筛选尚未被动态干预作废的有效黑板证据包。

    Args:
        state: 含证据池与失效编号的黑板状态。

    Returns:
        仍然有效的证据包列表。
    """
    invalidated = set(state.get("invalidated_evidence_ids") or [])
    return [
        evidence
        for evidence in (state.get("evidence_pool") or [])
        if evidence.get("evidence_id") not in invalidated
    ]


def tool_audit_record(execution: ToolExecution) -> ToolAuditRecord:
    """把一次工具执行转换为可入库的审计记录。"""
    return project_tool_audit(execution)


def build_evidence(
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
) -> EvidenceRecord:
    """通过已装配的证据投影策略构建一次 Agent 运行的黑板证据包。"""
    projector = get_research_strategies().projector or DEFAULT_EVIDENCE_PROJECTOR
    return projector.build_evidence(
        evidence_id=evidence_id,
        agent_id=agent_id,
        role=role,
        channel=channel,
        goal=goal,
        status=status,
        summary=summary,
        ledger=ledger,
        elapsed=elapsed,
        key_metrics=key_metrics,
        platform_items=platform_items,
        time_references=time_references,
    )


def build_transition(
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
) -> AgentTransition:
    """通过已装配的证据投影策略构建一次 Agent 运行的生命周期审计跃迁。"""
    projector = get_research_strategies().projector or DEFAULT_EVIDENCE_PROJECTOR
    return projector.build_transition(
        agent_id=agent_id,
        role=role,
        task_id=task_id,
        agent_type=agent_type,
        state_from=state_from,
        state_to=state_to,
        decision_reason=decision_reason,
        ledger=ledger,
        elapsed=elapsed,
        scratch_files=scratch_files,
    )


def publish_board(
    *,
    task_key: str,
    role: str,
    evidence: EvidenceRecord,
    ledger: ToolLedgerPort,
    elapsed: float,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """把一次 Agent 运行结果写入 Team 任务板。

    Args:
        task_key: 任务板行标识。
        role: 业务角色。
        evidence: 本次运行的证据包。
        ledger: 本次运行的工具账本。
        elapsed: 本次运行耗时（秒）。
        extra: 附加到任务板结果的字段（如 model_tier）。

    Returns:
        写入任务板的结果字典。
    """
    result: dict[str, Any] = {
        "task_id": task_key,
        "role": role,
        "status": evidence["status"],
        "summary": evidence["summary"],
        "evidence_ids": [evidence["evidence_id"]],
        "tool_records": [tool_audit_record(execution) for execution in ledger.executions],
        "gaps": list(ledger.gaps),
        "elapsed": elapsed,
    }
    if extra:
        result.update(extra)
    board = current_task_board()
    if board is not None:
        if evidence["status"] == "error":
            board.fail(task_key, "；".join(ledger.gaps) or "agent failed", result)
        else:
            board.complete(task_key, result)
    return result


__all__ = [
    "active_evidence",
    "build_evidence",
    "build_transition",
    "publish_board",
    "tool_audit_record",
]
