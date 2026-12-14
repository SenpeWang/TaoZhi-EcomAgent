"""将受信运行器的 Agent JSON 报告归档到评测中心，账号归属由执行导入的运维人员指定。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Annotated, Literal

from evals.center.publish import (
    AGENT_DATASET,
    SCOPE_VALUES,
    _milliseconds,
    apply_dataset_fields,
    judge_summary,
)
from pydantic import BaseModel, Field, StrictBool, StrictInt

from taozhi.domain.research import ALL_RESEARCH_TOOLS

from .cases import AGENT_BENCHMARK_CASES
from .contracts import REPORT_SCHEMA_VERSION, expectation_notes
from .reporting import FAILURE_LABELS, TOOL_OUTCOMES, TOOL_PARAMETERS, fingerprint

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Count = Annotated[int, Field(ge=0, strict=True)]
Status = Literal["passed", "failed", "unassessable"]


class Issue(BaseModel):
    """报告中的一条判定问题明细。"""

    failure_type: str
    tool_name: str | None = None
    step: Count | None = None


class Verdict(BaseModel):
    """单条判定结论：判定器、维度、状态与问题清单。"""

    judge: Literal[
        "Observation",
        "ExecutionStatusJudge",
        "ToolExecutionJudge",
        "ReferenceFactJudge",
        "ToolBoundaryJudge",
        "DeliverableJudge",
        "SteeringJudge",
        "AntiHallucinationJudge",
        "BudgetJudge",
        "QuickAnswerJudge",
        "CoordinatorToolJudge",
        "RefusalJudge",
        "ReplayObservationJudge",
    ]
    dimension: Literal["outcome", "trajectory", "governance"]
    status: Status
    failure_type: str | None = None
    issues: list[Issue] = Field(default_factory=list)


class Annotation(BaseModel):
    """工具参数核对标注。"""

    tool_name: str
    keys: list[str]


class Step(BaseModel):
    """工具轨迹中的单步调用记录。"""

    tool_name: str
    status: str | None = None
    step: Count | None = None
    data_count: Count | None = None
    dispatched: StrictBool | None = None
    parameters_match: StrictBool | None = None
    parameter_keys: list[str] | None = None


class CaseRecord(BaseModel):
    """报告中的单条用例结果。"""

    case_id: Identifier
    case_sha256: Digest
    suite: Literal["benchmark", "golden", "regression", "challenge", "security"]
    status: Status
    score: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None
    hard_failure: StrictBool
    trace_id: Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")] | None = None
    expectation_notes: list[str]
    expected_tools: list[str]
    forbidden_tools: list[str]
    expected_parameters: list[Annotation]
    steps: list[Step] | None
    steps_complete: StrictBool | None
    verdicts: list[Verdict]


class Gate(BaseModel):
    """报告的门禁结论。"""

    passed: StrictBool


class Baseline(BaseModel):
    """报告引用的基线摘要。"""

    baseline_sha256: Digest


class Ratio(BaseModel):
    """分子与分母型比率指标。"""

    numerator: Count
    denominator: Count


class Tokens(BaseModel):
    """Token 使用与调用覆盖率统计。"""

    call_coverage_among_known: Ratio
    measured_prompt_tokens: Count | None
    measured_completion_tokens: Count | None


class Metrics(BaseModel):
    """报告的汇总指标。"""

    selected: Count
    passed: Count
    failed: Count
    unassessable: Count
    required_tool_coverage: Ratio
    parameter_accuracy: Ratio
    reference_fact_coverage: Ratio
    token_usage: Tokens
    latency_p50_seconds: float | None = None
    latency_p95_seconds: float | None = None


class AgentReport(BaseModel):
    """受信运行器产出的 Agent 评测报告结构。"""

    schema_version: StrictInt
    run_id: Identifier
    timestamp: str
    mode: Literal["live"]
    git_sha: Annotated[str, Field(pattern=r"^[a-f0-9]{7,64}$")] | None = None
    dataset_sha256: Digest
    judges_sha256: Digest
    transcript_sha256: Digest | None = None
    counterexamples_sha256: Digest | None = None
    model_config_sha256: Digest | None = None
    gate: Gate
    comparison: Baseline | None = None
    metrics: Metrics
    case_results: list[CaseRecord] = Field(min_length=1)


def _tool(name: str) -> str:
    """把未登记的工具名归一为 unknown。

    Args:
        name: 原始工具名。

    Returns:
        登记过的工具名，或 unknown。
    """
    return name if name in ALL_RESEARCH_TOOLS else "unknown"


def _expected(row: CaseRecord, definition: dict) -> list[str]:
    """把用例期望展开为可展示的预期说明列表。

    Args:
        row: 报告的逐例记录。
        definition: 仓库中的用例定义。

    Returns:
        预期说明列表。
    """
    expected = [f"必须调用 {_tool(tool)}" for tool in row.expected_tools]
    expected.extend(f"禁止派发 {_tool(tool)}" for tool in row.forbidden_tools)
    for rule in row.expected_parameters:
        keys = sorted(TOOL_PARAMETERS.intersection(rule.keys))
        if keys:
            expected.append(f"{_tool(rule.tool_name)} 需核对参数 {'、'.join(keys)}")
    if definition:
        if row.expectation_notes != expectation_notes(definition):
            raise ValueError(f"{row.case_id} 的预期说明与登记的用例版本不符")
        expected.extend(row.expectation_notes)
    return expected


def _verdict(check: Verdict) -> dict:
    """把报告判定投影为入库逐例结论字典。

    Args:
        check: 报告中的单条判定。

    Returns:
        入库用判定字典。
    """
    issues = [
        {
            "failure_type": issue.failure_type
            if issue.failure_type in FAILURE_LABELS
            else "unclassified",
            "reason": FAILURE_LABELS.get(issue.failure_type, "未分类故障"),
            "tool_name": _tool(issue.tool_name) if issue.tool_name is not None else None,
            "step": issue.step,
        }
        for issue in check.issues
    ]
    return {
        "judge": check.judge,
        "dimension": check.dimension,
        "status": check.status,
        "reason": FAILURE_LABELS.get(
            check.failure_type, "判定通过" if check.status == "passed" else "判定未通过"
        ),
        "issues": issues,
    }


def _dataset_projection(raw: dict) -> tuple[dict, bool]:
    """解析报告对应的数据集版本：内嵌描述符优先，其次按内容摘要反查，不匹配时显式失败。"""
    from evals.center import datasets

    block = raw.get("dataset")
    if isinstance(block, dict) and block.get("version") and block.get("suite") == AGENT_DATASET:
        version = str(block["version"])
        fields = datasets.dataset_fields(version, AGENT_DATASET)
        expected = fields["content_sha256"]
        embedded = block.get("content_sha256")
        if embedded and expected and embedded != expected:
            raise ValueError(
                f"报告内嵌数据集摘要与 {version} 描述符不一致：期望 {expected} 实际 {embedded}"
            )
        return fields, True
    version = datasets.version_for_content_sha(AGENT_DATASET, raw.get("dataset_sha256") or "")
    if version:
        return datasets.dataset_fields(version, AGENT_DATASET), True
    raise ValueError("报告缺少已登记的数据集版本或内容摘要不匹配")


def project_report(raw: dict) -> tuple[dict, list[dict]]:
    """校验汇总与明细，对所有可展示字段作投影，避免原始运行数据入库。

    Args:
        raw: 运行器产出的报告对象。

    Returns:
        (批次字段, 逐例判定列表)；批次字段包含数据集版本归属与可比性标记。
    """
    report = AgentReport.model_validate(raw)
    if report.schema_version != REPORT_SCHEMA_VERSION:
        raise ValueError(f"评测报告版本无效：{report.schema_version}")
    if report.transcript_sha256 or report.counterexamples_sha256:
        raise ValueError("真实调研报告不能声明合成回放来源")
    counts = Counter(row.status for row in report.case_results)
    ids = {row.case_id for row in report.case_results}
    if len(ids) != len(report.case_results) or len(ids) != report.metrics.selected:
        raise ValueError("报告的用例数或唯一编号不一致")
    if any(
        counts[status] != getattr(report.metrics, status)
        for status in ("passed", "failed", "unassessable")
    ):
        raise ValueError("报告的各状态数量与逐例结果不一致")
    created_at = datetime.strptime(report.timestamp, "%Y%m%d_%H%M%S_%f").replace(
        tzinfo=timezone.utc
    )
    dataset, comparable = _dataset_projection(raw)
    metrics = report.metrics.token_usage.model_dump(exclude={"call_coverage_among_known"})
    provenance = report.model_dump(
        include={"transcript_sha256", "counterexamples_sha256", "model_config_sha256"},
        exclude_none=True,
    )
    provenance["comparable"] = bool(comparable)
    metrics["provenance"] = provenance
    ratios = {
        key: getattr(report.metrics, key)
        for key in ("required_tool_coverage", "parameter_accuracy", "reference_fact_coverage")
    }
    ratios["call_coverage_among_known"] = report.metrics.token_usage.call_coverage_among_known
    for key, ratio in ratios.items():
        if ratio.numerator > ratio.denominator:
            raise ValueError("指标分子不能超过可判定分母")
        metrics[key] = {
            **ratio.model_dump(),
            "rate": round(ratio.numerator / ratio.denominator, 4) if ratio.denominator else None,
        }
    scores = [row.score for row in report.case_results if row.score is not None]
    usage = report.metrics.token_usage
    prompt_tokens = usage.measured_prompt_tokens
    completion_tokens = usage.measured_completion_tokens
    total_tokens = (
        None
        if prompt_tokens is None and completion_tokens is None
        else (prompt_tokens or 0) + (completion_tokens or 0)
    )
    selected = len(report.case_results)
    scope = raw.get("scope") if raw.get("scope") in SCOPE_VALUES else "full"
    catalog = {(case["id"], fingerprint(case)): case for case in AGENT_BENCHMARK_CASES}
    rows = []
    for row in report.case_results:
        definition = catalog.get((row.case_id, row.case_sha256), {})
        steps = (
            None
            if row.steps is None
            else [
                {
                    "tool_name": _tool(step.tool_name),
                    "status": step.status if step.status in TOOL_OUTCOMES else None,
                    "step": step.step,
                    "data_count": step.data_count,
                    "dispatched": step.dispatched,
                    "parameters_match": step.parameters_match,
                    "parameter_keys": sorted(TOOL_PARAMETERS.intersection(step.parameter_keys))
                    if step.parameter_keys is not None
                    else None,
                }
                for step in row.steps
            ]
        )
        rows.append(
            {
                "case_id": row.case_id,
                "case_sha256": row.case_sha256,
                "name": definition.get("name", row.case_id),
                "category": definition.get("category"),
                "suite": row.suite,
                "status": row.status,
                "score": row.score,
                "hard_failure": row.hard_failure,
                "trace_id": row.trace_id,
                "expected": _expected(row, definition),
                "observed": steps,
                "steps_complete": row.steps_complete,
                "verdicts": [_verdict(check) for check in row.verdicts],
            }
        )
    run = {
        "run_id": report.run_id,
        "created_at": created_at,
        "mode": report.mode,
        "git_sha": report.git_sha,
        "eval_kind": "agent",
        "report_sha256": fingerprint(raw),
        "dataset_sha256": report.dataset_sha256,
        "judges_sha256": report.judges_sha256,
        "baseline_sha256": report.comparison.baseline_sha256 if report.comparison else None,
        "metrics": metrics,
        "gate_passed": report.gate.passed,
        **{s + "_cases": counts[s] for s in ("passed", "failed", "unassessable")},
        "schema_version": report.schema_version,
        "dataset_name": AGENT_DATASET,
        "pass_rate": round(counts["passed"] / selected, 4) if selected else None,
        "mean_score": round(sum(scores) / len(scores), 4) if scores else None,
        "latency_p50_ms": _milliseconds(report.metrics.latency_p50_seconds),
        "latency_p95_ms": _milliseconds(report.metrics.latency_p95_seconds),
        "total_tokens": total_tokens,
        "judges": judge_summary(rows),
        "scope": scope,
    }
    apply_dataset_fields(run, dataset)
    return run, rows
