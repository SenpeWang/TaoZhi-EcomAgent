"""调研 Host 的交付检查与独立验收（确定性检查 + 独立模型复核）。"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from taozhi.domain import telemetry
from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.rag_verification import numbers_supported
from taozhi.domain.research_host import (
    AcceptanceOutcome,
    Check,
    CheckOutcome,
    CheckType,
)

_URL = re.compile(r"https?://[^\s)\]}>\"']+")
_DOC_REF = re.compile(r"DOC_[A-Za-z0-9_-]+|《[^》]{2,80}》")
_HEADING = re.compile(r"^#{1,6}\s+\S+", re.M)


class AcceptanceSchema(BaseModel):
    """独立验收结构化输出：只判定报告是否可交付，不重写报告。"""

    outcome: str = Field(default="unknown", description="pass/fail/unknown")
    reason: str = Field(default="", description="判定理由，指向具体缺口")
    findings: list[str] = Field(default_factory=list, description="逐项发现")


def _evidence_text(evidence: list[dict]) -> str:
    """把证据账本投影为供检查使用的纯文本。"""
    chunks = []
    for item in evidence:
        if not isinstance(item, dict):
            continue
        chunks.append(str(item.get("summary") or ""))
        chunks.append(" ".join(str(value) for value in (item.get("key_metrics") or [])))
        chunks.append(
            " ".join(str(value) for value in (item.get("gaps_or_errors") or item.get("gaps") or []))
        )
    return "\n".join(chunks)


def run_self_checks(report: str, result: dict, evidence: list[dict]) -> list[Check]:
    """执行规格要求的确定性检查并返回回执（不调用模型）。"""
    ok_evidence = [item for item in evidence if item.get("status") == "ok"]
    source_text = _evidence_text(ok_evidence)
    checks: list[Check] = []
    citations = _URL.findall(report) + _DOC_REF.findall(report)
    checks.append(
        Check(
            id="chk_citation",
            mission_id="",
            run_id="",
            check_type=CheckType.CITATION_GROUNDED.value,
            outcome=(CheckOutcome.PASS if citations or not ok_evidence else CheckOutcome.FAIL),
            subject="report",
            coverage={"citations": len(citations), "evidence": len(ok_evidence)},
            evidence=({"count": len(citations)},),
        )
    )
    numbers_outcome = CheckOutcome.PASS
    if report and source_text:
        try:
            body = re.sub(r"(?m)^#{1,6}\s+.*$", "", report)
            numbers_outcome = (
                CheckOutcome.PASS
                if numbers_supported(body, source_text, question="")
                else CheckOutcome.FAIL
            )
        except Exception:
            numbers_outcome = CheckOutcome.UNKNOWN
    checks.append(
        Check(
            id="chk_numbers",
            mission_id="",
            run_id="",
            check_type=CheckType.NUMBERS_SUPPORTED.value,
            outcome=numbers_outcome,
            subject="report",
            coverage={"evidence_chars": len(source_text)},
        )
    )
    subagents = [
        item
        for item in (result.get("subagents") or [])
        if isinstance(item, dict) and item.get("agent_type") != "synthesizer"
    ]
    with_tools = [item for item in subagents if item.get("tools")]
    checks.append(
        Check(
            id="chk_trace",
            mission_id="",
            run_id="",
            check_type=CheckType.TOOL_TRACE_COMPLETE.value,
            outcome=(
                CheckOutcome.PASS
                if subagents and len(with_tools) == len(subagents)
                else CheckOutcome.UNKNOWN
                if not subagents
                else CheckOutcome.FAIL
            ),
            subject="tool_trace",
            coverage={"subagents": len(subagents), "with_tools": len(with_tools)},
        )
    )
    sections = len(_HEADING.findall(report or ""))
    checks.append(
        Check(
            id="chk_sections",
            mission_id="",
            run_id="",
            check_type=CheckType.REPORT_SECTIONS.value,
            outcome=(
                CheckOutcome.PASS
                if len(report or "") >= 200 and sections >= 2
                else CheckOutcome.UNKNOWN
                if not report
                else CheckOutcome.FAIL
            ),
            subject="report",
            coverage={"chars": len(report or ""), "sections": sections},
        )
    )
    channels = {str(item.get("channel") or "") for item in ok_evidence if item.get("channel")}
    checks.append(
        Check(
            id="chk_coverage",
            mission_id="",
            run_id="",
            check_type=CheckType.EVIDENCE_COVERAGE.value,
            outcome=(
                CheckOutcome.PASS
                if ok_evidence and len(channels) >= 1
                else CheckOutcome.UNKNOWN
                if not evidence
                else CheckOutcome.FAIL
            ),
            subject="evidence",
            coverage={"channels": sorted(channels), "evidence": len(ok_evidence)},
        )
    )
    return checks


def run_independent_acceptance(
    report: str, evidence: list[dict], checks: list[Check]
) -> tuple[AcceptanceOutcome, str, list[str]]:
    """独立复核报告可交付性；模型不可用时返回 unknown，不冒充通过。"""
    evidence_text = _evidence_text(evidence)[:6000]
    check_lines = [f"- {check.check_type}: {check.outcome.value}" for check in checks]
    system, user = (
        "你是独立验收员，只判断报告是否可以交付，不得重写报告、不得补造事实。",
        "报告：\n"
        + (report or "")[:12000]
        + "\n\n证据账本：\n"
        + evidence_text
        + "\n\n自检回执：\n"
        + "\n".join(check_lines)
        + "\n\n只输出 JSON：outcome(pass/fail/unknown)、reason、findings。"
        " 只有报告结论均能由证据支撑且自检无 fail 时才 pass；证据不足时 unknown，明显编造或不完整时 fail。",
    )
    try:
        with get_model_runtime().client(tier=ModelTier.STRONG) as llm:
            raw = llm.chat_json(
                prompt=user,
                schema=AcceptanceSchema,
                tier=ModelTier.STRONG,
                system=system,
                retries=1,
            )
        parsed = raw if isinstance(raw, AcceptanceSchema) else AcceptanceSchema.model_validate(raw)
        outcome = {"pass": AcceptanceOutcome.PASS, "fail": AcceptanceOutcome.FAIL}.get(
            parsed.outcome, AcceptanceOutcome.UNKNOWN
        )
        return outcome, parsed.reason, list(parsed.findings)
    except Exception as exc:
        telemetry.record_diagnostic("research.acceptance", "fallback", exc)
        return AcceptanceOutcome.UNKNOWN, "独立验收模型不可用，保持待验收状态", []
