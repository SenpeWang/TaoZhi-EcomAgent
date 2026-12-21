"""市场调研多智能体领域规则与安全护栏（Domain Layer，纯标准库实现）。

本模块不依赖任何 Web 框架、数据库、LangGraph、配置或大模型客户端，
只负责承载以下业务不变量（绝不替智能体硬编码执行步骤顺序）：
1. 调研意图与工具白名单边界（ResearchScope / enforce_tool_allowed）；
2. 多智能体并行预算与任务授权裁剪（ResearchBudget / authorize_subagent_tasks）；
3. 硬性停止与应急收敛判定（StopReason / evaluate_hard_stop）；
4. 运行期纠偏影响范围识别（SteeringImpact / classify_steering_impact）。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, TypedDict

from .agent_catalog import agent_display_name
from .errors import Denied
from .ranking import tokenize_zh
from .text_guard import detect_injection

WEB_TOOLS: tuple[str, ...] = ("search_web", "fetch_web_page")
DOC_TOOLS: tuple[str, ...] = ("search_documents", "read_document_section")
INTERNAL_DATA_TOOLS: tuple[str, ...] = (
    "query_business_metrics",
    "query_internal_inventory",
)
SOURCING_TOOLS: tuple[str, ...] = (
    "search_1688",
    "search_amazon",
    "fetch_product_detail",
)
SOURCE_TOOLS: tuple[str, ...] = WEB_TOOLS + SOURCING_TOOLS + DOC_TOOLS + INTERNAL_DATA_TOOLS
CLOCK_TOOL = "get_current_time"
UTILITY_TOOLS: tuple[str, ...] = (
    CLOCK_TOOL,
    "calculate_unit_economics",
    "get_exchange_rate",
    "analyze_dataset",
    "read_workspace_artifact",
)
ALL_RESEARCH_TOOLS: tuple[str, ...] = SOURCE_TOOLS + UTILITY_TOOLS

_SOURCING_PATTERN = re.compile(
    r"工厂|出厂|批发|1688|货源|起订|供应商|供货|打样|工艺|亚马逊|amazon|跨境|比价|毛利|套利|全景|全面|底价",
    re.IGNORECASE,
)
_WEB_PATTERN = re.compile(r"差评|好评|痛点|消费者|买家|卖点|竞品|热销|评价|全网|网页|趋势|口碑")
_DOCUMENT_PATTERN = re.compile(r"《[^》]+》")
_CJK_MID_SENTENCE_WRAP_RE = re.compile(r"(?<=[，、；])\n{1,2}(?=[\u4e00-\u9fff0-9A-Za-z])")


def report_document_excerpts(evidence: dict) -> list[dict[str, str]]:
    """返回可随调研报告送审的文档编号和工具原文片段，并展开句中硬换行。"""
    if evidence.get("status") != "ok":
        return []
    excerpts = []
    for items in evidence.get("platform_items", {}).values():
        for item in items:
            if item.get("source") != "local-document" or item.get("level") not in (1, 2):
                continue
            doc_id = item.get("doc_id")
            raw_snippet = item.get("snippet")
            if doc_id and raw_snippet and not detect_injection(raw_snippet)[0]:
                snippet = _CJK_MID_SENTENCE_WRAP_RE.sub("", str(raw_snippet))
                excerpts.append({"doc_id": doc_id, "snippet": snippet})
    return excerpts


class StopReason(str, Enum):
    """调研多智能体系统终止/流转原因枚举。"""

    CONTINUE = "continue"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    MAX_TURNS = "max_turns"
    ERROR = "error"

    def __str__(self) -> str:
        """返回原始字符串枚举值。"""
        return str(self.value)


class ResearchStatus(str, Enum):
    """调研任务的运行状态。"""

    RUNNING = "RUNNING"
    REPORTING = "REPORTING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"

    def __str__(self) -> str:
        """返回原始字符串枚举值。"""
        return str(self.value)


class AgentRunState(str, Enum):
    """审计轨迹中单个智能体的生命周期状态。"""

    SPAWNED = "SPAWNED"
    ANSWERING = "ANSWERING"
    COORDINATING = "COORDINATING"
    SYNTHESIZING = "SYNTHESIZING"
    COMPLETED = "COMPLETED"
    PARTIAL_OR_FAILED = "PARTIAL_OR_FAILED"

    def __str__(self) -> str:
        """返回原始字符串枚举值。"""
        return str(self.value)


class ToolCaller(str, Enum):
    """工具调用者身份；能力策略按调用者而不是按固定角色绑定工具。"""

    ORCHESTRATOR = "orchestrator"
    QUICK_ANSWER = "quick_answer"
    RESEARCH_WORKER = "research_worker"
    SYNTHESIZER = "synthesizer"

    def __str__(self) -> str:
        """返回原始字符串枚举值。"""
        return str(self.value)


@dataclass(frozen=True)
class ResearchScope:
    """调研业务边界与合法工具集。"""

    needs_sourcing: bool
    allowed_tools: tuple[str, ...]
    forbidden_tools: tuple[str, ...]


@dataclass(frozen=True)
class ResearchBudget:
    """多智能体系统硬性运行预算（数值由外层配置或调用方传入）。"""

    max_turns: int = 5
    max_parallel_subagents: int = 4
    max_subagent_steps: int = 3
    max_coordinator_tool_calls: int = 2
    timeout_seconds: float = 180.0


DEFAULT_OUTPUT_FORMAT = "findings_summary + key_metrics + gaps_or_errors 三段式结论"
DEFAULT_SOURCE_GUIDANCE = "优先官方/规格/平台原始页面，保留 URL 与数据时间"
DEFAULT_TASK_BOUNDARIES = "只覆盖本目标，不重复其他子任务，不补充未授权渠道"


@dataclass(frozen=True)
class SubagentTaskSpec:
    """主协调代理动态生成的单个子智能体派工简报。"""

    task_id: str
    role: str
    goal: str
    suggested_tools: tuple[str, ...] = ()
    seed_queries: tuple[str, ...] = ()
    channel_hint: str = "auto"
    output_format: str = DEFAULT_OUTPUT_FORMAT
    source_guidance: str = DEFAULT_SOURCE_GUIDANCE
    boundaries: str = DEFAULT_TASK_BOUNDARIES
    expected_evidence: str = "可核对的来源、关键数字与缺口"
    model_tier: str = "fast"
    context_brief: str = ""


def step_signature(
    *,
    role: str,
    goal: str,
    seed_queries: Sequence[str] = (),
    channel_hint: str = "auto",
    allowed_tools: Sequence[str] = (),
    context_brief: str = "",
) -> str:
    """基于子任务核心契约生成确定性 SHA-256 步骤签名，用于断点续跑与幂等工件复用。"""
    canonical = {
        "role": (role or "").strip(),
        "goal": re.sub(r"\s+", " ", (goal or "").strip()),
        "seed_queries": sorted(
            {re.sub(r"\s+", " ", str(q).strip()) for q in seed_queries if str(q).strip()}
        ),
        "channel_hint": (channel_hint or "auto").strip(),
        "allowed_tools": sorted({str(t).strip() for t in allowed_tools if str(t).strip()}),
        "context_brief": re.sub(r"\s+", " ", (context_brief or "").strip()),
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StepArtifact:
    """可持久化的原子调研步骤工件，支持失败恢复复用与离线确定性重放验证。"""

    signature: str
    task_id: str
    role: str
    goal: str
    seed_queries: tuple[str, ...]
    context_brief: str
    evidence: dict[str, Any]
    transition: dict[str, Any]
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """将步骤工件序列化为可入库 JSON 字典。"""
        return {
            "signature": self.signature,
            "task_id": self.task_id,
            "role": self.role,
            "goal": self.goal,
            "seed_queries": list(self.seed_queries),
            "context_brief": self.context_brief,
            "evidence": dict(self.evidence),
            "transition": dict(self.transition),
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> StepArtifact:
        """从持久化字典还原步骤工件。"""
        return cls(
            signature=str(raw.get("signature") or ""),
            task_id=str(raw.get("task_id") or ""),
            role=str(raw.get("role") or ""),
            goal=str(raw.get("goal") or ""),
            seed_queries=tuple(str(q) for q in (raw.get("seed_queries") or [])),
            context_brief=str(raw.get("context_brief") or ""),
            evidence=dict(raw.get("evidence") or {}),
            transition=dict(raw.get("transition") or {}),
            metadata=dict(raw.get("metadata") or {}),
        )


@dataclass(frozen=True)
class AuthorizedPlan:
    """经过领域边界与并发预算校验后的合法派工方案。"""

    tasks: tuple[SubagentTaskSpec, ...]
    guard_rejections: tuple[str, ...]


@dataclass(frozen=True)
class HardStopDecision:
    """领域硬性停止守卫的裁决结果。"""

    should_stop: bool
    force_synthesize: bool
    system_status: str
    stop_reason: StopReason
    rationale: str


@dataclass(frozen=True)
class SteeringImpact:
    """运行期动态干预（Steering）对既有事实池的参考失效范围。"""

    invalidate_web: bool
    invalidate_wholesale: bool


_EXPLICIT_DOC_ONLY = re.compile(r"只检索|仅使用企业|只使用企业知识库|仅检索企业|只用企业知识库")
_INTERNAL_DOC_PATTERN = re.compile(r"知识库|内部文档|制度|手册|内部资料|企业文档")
_INTERNAL_DATA_PATTERN = re.compile(
    r"指标|库存|订单|经营|销售额|营收|GMV|毛利|利润|成本|核算|汇率|FBA|统计|数据分析|对比表|工作区|产物",
    re.IGNORECASE,
)
_DEEP_READ_PATTERN = re.compile(r"整页|整章|全文|翻页|章节区间|连续精读|逐页|完整正文")
_CLOCK_PATTERN = re.compile(r"当前时间|系统时间|时钟|时区|几点|今日日期")
_ECON_PATTERN = re.compile(r"毛利|利润率|FBA|落地成本|单品经济|起订量|汇率|换算", re.IGNORECASE)
_ANALYZE_PATTERN = re.compile(r"敏感性矩阵|批量统计|统计分析|均值|中位数|工作区产物|共享工件")


def _targeted_doc_and_utility_tools(text: str) -> list[str]:
    """按外显意图筛选最小必需的文档深读与计算/时钟工具。"""
    selected: list[str] = list(
        DOC_TOOLS if _DEEP_READ_PATTERN.search(text) else ("search_documents",)
    )
    if _CLOCK_PATTERN.search(text):
        selected.append(CLOCK_TOOL)
    if _ECON_PATTERN.search(text):
        selected.extend(("calculate_unit_economics", "get_exchange_rate"))
    if _ANALYZE_PATTERN.search(text):
        selected.extend(("analyze_dataset", "read_workspace_artifact"))
    return selected


def classify_research_scope(
    user_query: str,
    steering_notes: Sequence[str] = (),
) -> ResearchScope:
    """根据用户诉求与实时干预指令按最小权限原则识别允许调用的工具白名单与禁用工具。"""
    combined = " ".join([user_query or "", *steering_notes]).strip()
    outside_titles = _DOCUMENT_PATTERN.sub(" ", combined).strip()
    has_doc = bool(_DOCUMENT_PATTERN.search(combined))
    explicit_doc_only = bool(_EXPLICIT_DOC_ONLY.search(outside_titles))
    needs_sourcing = bool(_SOURCING_PATTERN.search(outside_titles if has_doc else combined))
    needs_web = bool(_WEB_PATTERN.search(outside_titles if has_doc else combined))
    needs_internal_docs = has_doc or bool(_INTERNAL_DOC_PATTERN.search(combined))
    needs_internal_data = bool(_INTERNAL_DATA_PATTERN.search(combined))

    if explicit_doc_only:
        allowed = tuple(dict.fromkeys(_targeted_doc_and_utility_tools(outside_titles)))
        forbidden = tuple(tool for tool in ALL_RESEARCH_TOOLS if tool not in allowed)
    elif has_doc and not needs_sourcing and not needs_web:
        base_doc = _targeted_doc_and_utility_tools(outside_titles)
        if needs_internal_data:
            base_doc.extend(INTERNAL_DATA_TOOLS)
        allowed = tuple(dict.fromkeys(base_doc))
        forbidden = tuple(tool for tool in ALL_RESEARCH_TOOLS if tool not in allowed)
    elif needs_sourcing:
        allowed = ALL_RESEARCH_TOOLS
        forbidden: tuple[str, ...] = ()
    else:
        base: list[str] = [*WEB_TOOLS, "search_documents", CLOCK_TOOL]
        if needs_internal_docs:
            base.extend(DOC_TOOLS)
        if needs_internal_data:
            base.extend(INTERNAL_DATA_TOOLS)
            base.extend(UTILITY_TOOLS)
        allowed = tuple(dict.fromkeys(base))
        forbidden = tuple(tool for tool in ALL_RESEARCH_TOOLS if tool not in allowed)

    return ResearchScope(
        needs_sourcing=needs_sourcing,
        allowed_tools=allowed,
        forbidden_tools=forbidden,
    )


def tools_for_caller(caller: ToolCaller, scope: ResearchScope) -> tuple[str, ...]:
    """返回调用者能力范围内的 MCP 工具；分析师不持有工具。"""
    if caller is ToolCaller.SYNTHESIZER:
        return ()
    return scope.allowed_tools


def enforce_tool_allowed(tool_name: str, scope: ResearchScope, *, caller: ToolCaller) -> None:
    """领域硬守卫：拦截未知工具、越界工具与不允许工具调用的角色。"""
    if tool_name not in ALL_RESEARCH_TOOLS:
        raise Denied(
            f"未知工具 {tool_name} 未在领域工具契约中登记，已被拒绝执行",
            "UNKNOWN_TOOL",
            403,
        )
    if caller is ToolCaller.SYNTHESIZER:
        raise Denied("研报分析师不允许调用工具，只能使用黑板证据", "TOOL_NOT_GRANTED", 403)
    if tool_name in scope.forbidden_tools or tool_name not in scope.allowed_tools:
        raise Denied(
            f"工具 {tool_name} 超出当前调研边界，已被领域守卫拦截",
            "TOOL_OUT_OF_SCOPE",
            403,
        )


def _task_overlap(
    left_goal: str,
    left_queries: Sequence[str],
    right_goal: str,
    right_queries: Sequence[str],
) -> bool:
    """判断两个子任务的目标与起步查询是否高度重叠。"""
    left_text = " ".join([left_goal or "", *left_queries])
    right_text = " ".join([right_goal or "", *right_queries])
    left_tokens = set(tokenize_zh(left_text))
    right_tokens = set(tokenize_zh(right_text))
    if left_tokens and right_tokens:
        jaccard = len(left_tokens & right_tokens) / max(1, len(left_tokens | right_tokens))
        if jaccard >= 0.6:
            return True
    left_clean = re.sub(r"\s+", "", left_goal or "")
    right_clean = re.sub(r"\s+", "", right_goal or "")
    return (
        bool(left_clean and right_clean)
        and difflib.SequenceMatcher(None, left_clean, right_clean).ratio() >= 0.85
    )


def authorize_subagent_tasks(
    proposed: Sequence[SubagentTaskSpec],
    scope: ResearchScope,
    budget: ResearchBudget,
    history_goals: Sequence[str] = (),
    active_running: int = 0,
) -> AuthorizedPlan:
    """对派工简报做去重、全局在跑并发上限收敛并透传 model_tier。"""
    authorized: list[SubagentTaskSpec] = []
    rejections: list[str] = []
    seen_ids: set[str] = set()
    max_parallel = max(1, int(budget.max_parallel_subagents))
    available_slots = max(0, max_parallel - max(0, int(active_running)))
    history = [goal.strip() for goal in history_goals if goal and goal.strip()]

    for idx, task in enumerate(proposed):
        tid = (task.task_id or f"sub_{idx + 1}").strip()
        suffix = idx + 1
        while tid in seen_ids:
            tid = f"{(task.task_id or f'sub_{idx + 1}').strip()}_{suffix}"
            suffix += 1
        seen_ids.add(tid)
        goal = (task.goal or "收集与品类相关的客观市场事实").strip()
        queries = tuple(q.strip() for q in task.seed_queries if q and q.strip())

        if any(_task_overlap(goal, queries, previous, ()) for previous in history) or any(
            _task_overlap(goal, queries, item.goal, item.seed_queries) for item in authorized
        ):
            rejections.append(
                f"子任务 [{agent_display_name(task.role)}] 与已有任务目标重叠，已跳过"
            )
            continue

        if len(authorized) >= available_slots:
            rejections.append(
                f"子任务 [{agent_display_name(task.role)}] 超出单轮并发上限 {max_parallel}，本轮暂不派发"
            )
            continue

        suggested = tuple(tool for tool in task.suggested_tools if tool in scope.allowed_tools)
        ignored = [tool for tool in task.suggested_tools if tool not in scope.allowed_tools]
        if ignored:
            rejections.append(
                f"子任务 [{agent_display_name(task.role)}] 的建议工具越界已忽略：{','.join(ignored)}"
            )

        channel = (
            task.channel_hint
            if task.channel_hint in {"web", "sourcing"}
            else ("sourcing" if scope.needs_sourcing else "web")
        )
        tier = task.model_tier if task.model_tier in {"fast", "strong"} else "fast"
        authorized.append(
            SubagentTaskSpec(
                task_id=tid,
                role=task.role,
                goal=goal,
                suggested_tools=suggested,
                seed_queries=queries,
                channel_hint=channel,
                output_format=task.output_format or DEFAULT_OUTPUT_FORMAT,
                source_guidance=task.source_guidance or DEFAULT_SOURCE_GUIDANCE,
                boundaries=task.boundaries or DEFAULT_TASK_BOUNDARIES,
                expected_evidence=task.expected_evidence or "可核对的来源、关键数字与缺口",
                model_tier=tier,
                context_brief=(task.context_brief or "").strip(),
            )
        )

    return AuthorizedPlan(tasks=tuple(authorized), guard_rejections=tuple(rejections))


def evaluate_hard_stop(
    turn: int,
    elapsed_seconds: float,
    cancelled: bool,
    has_report: bool,
    evidence_count: int,
    budget: ResearchBudget,
) -> HardStopDecision:
    """评估硬停止条件（优先级：CANCELLED > COMPLETED > TIMEOUT > MAX_TURNS > CONTINUE）。

    注意：本函数不规定 Agent 的思考路径，仅守卫生命周期底线。
    """
    if cancelled:
        return HardStopDecision(
            should_stop=True,
            force_synthesize=False,
            system_status="CANCELLED",
            stop_reason=StopReason.CANCELLED,
            rationale="检测到任务取消请求，立即熔断终止后续协调与智能体调用。",
        )

    if has_report:
        return HardStopDecision(
            should_stop=True,
            force_synthesize=False,
            system_status="COMPLETED",
            stop_reason=StopReason.COMPLETED,
            rationale="终审研报已合成就绪，多智能体协同达成目标闭环。",
        )

    if budget.timeout_seconds > 0 and elapsed_seconds >= budget.timeout_seconds:
        if evidence_count > 0:
            return HardStopDecision(
                should_stop=True,
                force_synthesize=True,
                system_status="REPORTING",
                stop_reason=StopReason.TIMEOUT,
                rationale=(
                    f"全局耗时已达 {elapsed_seconds:.1f}s（上限 {budget.timeout_seconds:.1f}s），"
                    "停止新增探索并收敛现有证据生成研报。"
                ),
            )
        return HardStopDecision(
            should_stop=True,
            force_synthesize=False,
            system_status="TIMEOUT",
            stop_reason=StopReason.TIMEOUT,
            rationale=f"全局耗时已达上限（{budget.timeout_seconds:.1f}s）且无有效证据，终止调研任务。",
        )

    if turn > max(1, int(budget.max_turns)):
        return HardStopDecision(
            should_stop=True,
            force_synthesize=True,
            system_status="REPORTING",
            stop_reason=StopReason.MAX_TURNS,
            rationale=f"主协调轮次已达上限 {budget.max_turns}，收敛黑板现有证据生成终审研报。",
        )

    return HardStopDecision(
        should_stop=False,
        force_synthesize=False,
        system_status="RUNNING",
        stop_reason=StopReason.CONTINUE,
        rationale="预算充足且未触发熔断，继续由 Lead Agent 自主决策。",
    )


def classify_steering_impact(instruction: str) -> SteeringImpact:
    """判定中途干预指令可能影响的业务维度（供主脑参考失效清理）。"""
    text = (instruction or "").strip()
    if not text:
        return SteeringImpact(False, False)

    hits_sourcing = bool(_SOURCING_PATTERN.search(text))
    hits_web = bool(_WEB_PATTERN.search(text))
    return SteeringImpact(
        invalidate_web=hits_web,
        invalidate_wholesale=hits_sourcing,
    )


class ToolAuditRecord(TypedDict):
    """单次工具调用的客观审计记录。"""

    tool_name: str
    parameters: dict[str, Any]
    dispatched: bool
    status: str
    result_summary: str
    data_count: int
    elapsed: float


class AgentTransition(TypedDict):
    """一次 Agent 运行的生命周期与状态跃迁审计记录。"""

    agent_id: str
    role: str
    task_id: str
    agent_type: str
    state_from: str
    state_to: str
    decision_reason: str
    tools: list[ToolAuditRecord]
    elapsed: float
    scratch_files: list[str]


class EvidenceRecord(TypedDict):
    """子智能体回写黑板的证据包。"""

    evidence_id: str
    agent_id: str
    role: str
    channel: str
    goal: str
    summary: str
    key_metrics: list[str]
    gaps_or_errors: list[str]
    platform_items: dict[str, list[dict[str, Any]]]
    time_references: list[str]
    tool_counts: dict[str, int]
    status: str
    elapsed: float
