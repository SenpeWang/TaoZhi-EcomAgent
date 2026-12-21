"""市场调研多智能体默认可插拔策略：上下文预算压缩、证据审计投影与结构化研报合成。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

from taozhi.domain import telemetry
from taozhi.domain.agent.contracts import ToolExecution
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.context_budget import plan_sections
from taozhi.domain.interfaces.agent_runtime import ReportSynthesizer, ToolLedgerPort
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.research import (
    AgentTransition,
    EvidenceRecord,
    StepArtifact,
    ToolAuditRecord,
    report_document_excerpts,
)
from taozhi.domain.text_guard import sanitize_tool_preview

from .prompts import RESEARCH_PROMPTS


def summarize_research_context(hooks: Any, settings: Any, payload: str) -> str:
    """用快模型压缩较早调研证据摘要；失败返回空串，由调用方回退确定性结果。"""
    system, prompt = RESEARCH_PROMPTS.render(
        "research.context.compact",
        {"max_tokens": int(settings.context_summary_max_tokens), "payload": payload},
    )
    try:
        with get_model_runtime().client(
            on_attempt=hooks.model_call_observer("memory.compact")
        ) as llm:
            return llm.chat(
                prompt or "",
                tier=ModelTier.FAST,
                system=system or "",
                max_tokens=int(settings.context_summary_max_tokens),
            ).strip()
    except Exception as exc:
        telemetry.record_diagnostic("context.compact", "fallback", exc)
        return ""


class BudgetResearchContextCompressor:
    """按 Token 预算与窗口规划执行调研证据压缩的默认策略。"""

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
        memory = get_memory_system()
        section_tokens = memory.measure_window(
            {
                "working": working_block,
                "long_term": memory_block,
                "short_term": "".join(str(item.get("summary") or "") for item in active_evidence),
            },
            profile=profile,
        )
        should_summarize = settings.context_compression_enabled and bool(
            plan_sections(section_tokens, memory.context_budget(settings))
        )
        compaction = memory.compact_evidence(
            active_evidence,
            budget_tokens=int(settings.context_evidence_budget_tokens),
            keep_recent=int(settings.context_keep_recent_items),
            excerpt_chars=int(settings.memory_evidence_excerpt_chars),
            profile=profile,
            summarizer=(
                (lambda payload: summarize_research_context(hooks, settings, payload))
                if should_summarize
                else None
            ),
        )
        context_note = ""
        if compaction.dropped_ids:
            context_note = (
                "较早证据压缩摘要（原文以证据编号保存在操作账本，禁止改写其中数字）：\n"
                + compaction.summary
            )
        return compaction, section_tokens, context_note


def project_tool_audit(execution: ToolExecution) -> ToolAuditRecord:
    """把一次工具执行转换为可入库的审计记录。"""
    return {
        "tool_name": execution.name,
        "parameters": dict(execution.parameters),
        "dispatched": execution.dispatched,
        "status": execution.status,
        "result_summary": execution.summary,
        "data_count": execution.data_count,
        "elapsed": execution.elapsed,
    }


class DefaultEvidenceProjector:
    """默认的黑板证据包与生命周期审计跃迁投影策略。"""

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
    ) -> EvidenceRecord:
        """构建一次 Agent 运行的可序列化黑板证据包。"""
        return {
            "evidence_id": evidence_id,
            "agent_id": agent_id,
            "role": role,
            "channel": channel,
            "goal": goal,
            "status": status,
            "summary": sanitize_tool_preview(summary)[0],
            "key_metrics": [str(item) for item in key_metrics],
            "gaps_or_errors": list(ledger.gaps),
            "platform_items": {
                key: list(value[:20]) for key, value in (platform_items or {}).items() if value
            },
            "time_references": list(time_references),
            "tool_counts": ledger.counts(),
            "elapsed": elapsed,
        }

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
    ) -> AgentTransition:
        """构建一次 Agent 运行的生命周期审计跃迁。"""
        return {
            "agent_id": agent_id,
            "role": role,
            "task_id": task_id,
            "agent_type": agent_type,
            "state_from": state_from,
            "state_to": state_to,
            "decision_reason": decision_reason,
            "tools": [project_tool_audit(execution) for execution in ledger.executions],
            "elapsed": elapsed,
            "scratch_files": list(scratch_files),
        }


class StructuredReportSynthesizer:
    """默认的终审研报结构化证据组装与降级汇总渲染策略。"""

    def build_evidence_payload(self, active_ev: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """将有效黑板证据整理为结构化研报输入载荷。"""
        evidence_payload = [
            {
                "evidence_id": ev.get("evidence_id"),
                "role": agent_display_name(ev["role"]),
                "channel": ev.get("channel"),
                "status": ev.get("status"),
                "goal": ev.get("goal"),
                "summary": ev.get("summary"),
                "key_metrics": ev.get("key_metrics"),
                "gaps_or_errors": ev.get("gaps_or_errors"),
                "tool_counts": ev.get("tool_counts"),
                "time_references": ev.get("time_references", []),
            }
            for ev in active_ev
        ]
        for evidence, payload in zip(active_ev, evidence_payload):
            excerpts = report_document_excerpts(evidence)
            if excerpts:
                payload["document_excerpts"] = excerpts
        return evidence_payload

    def render_fallback_report(
        self,
        keyword: str,
        evidence: list[dict[str, Any]],
        error_type: str,
    ) -> Iterator[str]:
        """按现有实测证据逐节生成降级结构化报告。"""
        yield (
            f"# 【{keyword}】电商市场调研报告（降级结构化汇总）\n\n"
            f"> 注：终审大模型生成阶段发生异常（{error_type}），以下内容严格由各子智能体实测证据直接汇总，未作二次推演。"
        )
        if not evidence:
            yield "\n\n本次暂无可用实测证据。"
        for ev in evidence:
            yield (
                f"\n\n### {agent_display_name(ev['role'])}（{ev.get('status')}）\n"
                f"{ev.get('summary', '')}"
            )
            if ev.get("channel") != "clock" and ev.get("time_references"):
                yield "\n\n时间参照：" + "、".join(ev["time_references"])


DEFAULT_RESEARCH_CONTEXT_COMPRESSOR = BudgetResearchContextCompressor()
DEFAULT_EVIDENCE_PROJECTOR = DefaultEvidenceProjector()
DEFAULT_REPORT_SYNTHESIZER = StructuredReportSynthesizer()


def replay_step_artifacts(
    keyword: str,
    artifacts: Sequence[StepArtifact | Mapping[str, Any]],
    *,
    synthesizer: ReportSynthesizer | None = None,
) -> dict[str, Any]:
    """基于持久化步骤工件执行离线确定性重放，输出结构化证据载荷、降级报告与内容摘要哈希。"""
    active_synthesizer = synthesizer or DEFAULT_REPORT_SYNTHESIZER
    normalized = [
        item if isinstance(item, StepArtifact) else StepArtifact.from_dict(item)
        for item in artifacts
    ]
    evidences = [dict(item.evidence) for item in normalized if item.evidence]
    evidence_payload = active_synthesizer.build_evidence_payload(evidences)
    fallback_report = "".join(
        active_synthesizer.render_fallback_report(keyword, evidences, "replay_verification")
    )
    canonical = json.dumps(
        {"evidence_payload": evidence_payload, "fallback_report": fallback_report},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "keyword": keyword,
        "artifact_count": len(normalized),
        "signatures": [item.signature for item in normalized],
        "evidence_payload": evidence_payload,
        "fallback_report": fallback_report,
        "sha256": digest,
    }
