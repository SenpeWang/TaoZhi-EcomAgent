"""终审研报合成专家与长效知识库沉淀节点。"""

from __future__ import annotations

import json
import time
from typing import Any

from taozhi.config import get_settings
from taozhi.domain import telemetry
from taozhi.domain.agent.contracts import ArtifactMetadata
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.interfaces.agent_runtime import get_agent_runtime, get_research_strategies
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.research import (
    AgentRunState,
    ResearchStatus,
    StopReason,
)

from .evidence import active_evidence, build_transition
from .hooks import emit_progress, get_hooks
from .prompts import RESEARCH_PROMPTS
from .schemas import AutonomousAgentState
from .strategies import DEFAULT_REPORT_SYNTHESIZER
from .task_board import current_task_board


def synthesizer_node(state: AutonomousAgentState) -> dict[str, Any]:
    """终审研报合成专家（ModelTier.STRONG）：仅引用黑板实证生成带缺口声明的 Markdown 研报。"""
    t0 = time.perf_counter()
    hooks = get_hooks(state.get("hook_run_id", ""))
    keyword = state.get("keyword") or state.get("user_query") or ""
    user_query = state.get("user_query") or keyword
    outline = state.get("outline") or ["市场概况与用户痛点", "竞品价格带格局", "落地决策建议"]
    inbox = state.get("steering_inbox") or []
    active_ev = active_evidence(state)

    emit_progress(hooks, "[agent_handoff] 整合已核验黑板证据，转入终审研报合成", 85)
    agent_runtime = get_agent_runtime()
    workspace = agent_runtime.create_workspace(
        conversation_id=f"rep_{state.get('job_id', 'task')}_{int(time.time())}",
        role=agent_display_name("research.synthesizer"),
    )

    synthesizer = get_research_strategies().synthesizer or DEFAULT_REPORT_SYNTHESIZER
    with telemetry.node_span(
        "context.prepare_report", "CHAIN", {"context.evidence_count": len(active_ev)}
    ) as span:
        evidence_payload = synthesizer.build_evidence_payload(active_ev)

        steer_block = (
            f"\n【运行期动态干预要求（必须显式回应落地）】：{'；'.join(inbox)}\n" if inbox else ""
        )
        system, prompt = RESEARCH_PROMPTS.render(
            "research.synthesizer.report",
            {
                "keyword": keyword,
                "user_query": user_query,
                "outline_joined": "；".join(outline),
                "steer_block": steer_block,
                "evidence_count": len(evidence_payload),
                "evidence_json": json.dumps(evidence_payload, ensure_ascii=False),
            },
        )
        if span is not None:
            span.set_attribute("context.output_chars", len(prompt))

    emit_progress(hooks, "[agent_start] 调研报告分析师开始撰写报告", 90)
    try:
        with get_model_runtime().client(
            tier=ModelTier.STRONG,
            on_attempt=hooks.model_call_observer("research.synthesizer"),
        ) as llm:
            try:
                final_report = llm.chat(
                    prompt,
                    tier=ModelTier.STRONG,
                    system=system or "",
                    on_delta=hooks.result_delta_fn,
                    on_reset=hooks.result_reset_fn,
                )
                if not final_report:
                    raise ValueError("模型未返回报告正文")
            except Exception as exc:
                telemetry.record_diagnostic("workflow.report", "fallback", exc)
                parts: list[str] = []
                for section in synthesizer.render_fallback_report(
                    keyword, active_ev, type(exc).__name__
                ):
                    parts.append(section)
                    if hooks.result_delta_fn:
                        hooks.result_delta_fn(section)
                final_report = "".join(parts)

        art_meta = ArtifactMetadata(summary=f"【{keyword}】电商多智能体调研报告", user_facing=True)
        art_file = workspace.write_artifact(
            "market_research_report.md", final_report, metadata=art_meta
        )
    finally:
        workspace.cleanup()
    elapsed = round(time.perf_counter() - t0, 2)
    emit_progress(
        hooks,
        f"[agent_end] 调研报告分析师完成报告 · {len(final_report)} 字符（耗时 {elapsed}s）",
        95,
    )

    transition = build_transition(
        agent_id=workspace.conversation_id,
        role="research.synthesizer",
        task_id="",
        agent_type="synthesizer",
        state_from=AgentRunState.SYNTHESIZING.value,
        state_to=AgentRunState.COMPLETED.value,
        decision_reason=state.get("decision_reason", ""),
        ledger=agent_runtime.create_ledger(),
        elapsed=elapsed,
        scratch_files=tuple(workspace.get_scratch_files()),
    )
    return {
        "report": final_report,
        "artifacts": [str(art_file)],
        "audit_trail": [transition],
        "system_status": (
            ResearchStatus.COMPLETED.value
            if state.get("stop_reason") == StopReason.CONTINUE.value
            else state.get("system_status", ResearchStatus.COMPLETED.value)
        ),
    }


def archive_research(state: AutonomousAgentState) -> dict[str, Any]:
    """终态沉淀节点：仅在非取消状态下将大纲与实测摘要写入租户长效知识库。"""
    board = current_task_board()
    if board is not None:
        board.cancel_incomplete()
    if bool(state.get("cancelled", False)):
        return {"system_status": ResearchStatus.CANCELLED.value}

    keyword = state.get("keyword") or ""
    tenant_id = state.get("tenant_id") or "default"
    report = state.get("report") or ""
    final_status = (
        ResearchStatus.ERROR.value
        if state.get("system_status") == ResearchStatus.ERROR.value and not report
        else (
            ResearchStatus.TIMEOUT.value
            if state.get("stop_reason") == StopReason.TIMEOUT.value and not report
            else ResearchStatus.COMPLETED.value
        )
    )
    evidence = active_evidence(state)
    if evidence and all(ev.get("channel") == "clock" for ev in evidence):
        return {"system_status": final_status}
    outline = state.get("outline") or []
    settings = get_settings()
    refs = [str(ev.get("evidence_id") or "") for ev in evidence if ev.get("evidence_id")]
    try:
        mem = get_memory_system()
        if keyword and outline:
            mem.remember_fact(
                tenant_id=tenant_id,
                subject=keyword,
                predicate="全景调研大纲",
                object_val="；".join(outline),
                confidence=1.0,
                source="research_archive",
                source_refs=refs,
            )
        if keyword and report:
            mem.remember_fact(
                tenant_id=tenant_id,
                subject=keyword,
                predicate="全景调研报告摘要",
                object_val=report[: int(settings.memory_report_excerpt_chars)],
                confidence=0.95,
                source="research_archive",
                source_refs=refs,
            )
    except Exception as exc:
        telemetry.record_diagnostic("storage.memory", "skipped", exc)

    return {"system_status": final_status}
