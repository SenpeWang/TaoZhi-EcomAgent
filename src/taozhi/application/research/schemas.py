"""市场调研多智能体结构化输出契约与全局黑板状态定义。"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Dict, List, Literal

from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import TypedDict

from taozhi.domain.research import EvidenceRecord


class LeadSubtaskSchema(BaseModel):
    """协调员动态派发子任务的结构化规约。"""
    role: Literal[
        "research.market_intelligence", "research.sourcing",
        "research.amazon_benchmark", "research.generalist",
    ] = Field(description="执行角色编号：市场情报、采购、亚马逊比价或综合调研")
    goal: str = Field(description="本轮指派给该子智能体的明确调查目标")
    suggested_tools: List[str] = Field(default_factory=list, description="建议工具，仅作参考，不再硬性限制调用")
    seed_queries: List[str] = Field(default_factory=list, description="建议起步检索关键词或网址列表")
    channel_hint: Literal["web", "sourcing", "auto"] = "auto"
    output_format: str = Field(default="findings_summary + key_metrics + gaps_or_errors 三段式结论", description="期望交付格式")
    source_guidance: str = Field(default="优先官方/规格/平台原始页面，保留 URL 与数据时间", description="来源要求")
    boundaries: str = Field(default="只覆盖本目标，不重复其他子任务，不补充未授权渠道", description="任务边界")
    expected_evidence: str = Field(default="可核对的来源、关键数字与缺口", description="预期证据")
    model_tier: Literal["fast", "strong"] = Field(default="fast", description="该子任务使用的模型层级")


class LeadTaskStepSchema(BaseModel):
    """Lead 维护的工作记忆步骤：三态进度与可追溯备注。"""

    id: int = Field(description="步骤编号，从 1 开始，服务端按编号去重排序")
    title: str = Field(description="具体可执行的子步骤名称")
    status: Literal["pending", "in_progress", "completed"] = Field(description="步骤状态")
    notes: str = Field(default="", description="失败尝试、关键结论或避坑记录")


class SubagentFindingsSchema(BaseModel):
    """子智能体基于工具实测的交卷结论。"""

    model_config = ConfigDict(extra="forbid")

    findings_summary: str = Field(description="基于工具实测结果的客观结论摘要")
    key_metrics: List[str] = Field(
        default_factory=list,
        description="从工具结果直接提取的关键数据事实（含价格/起订量/销量/痛点，严禁编造）",
    )
    gaps_or_errors: List[str] = Field(
        default_factory=list,
        description="客观存在的空结果、抓包失败或尚待补充的缺口",
    )


class LeadToolArguments(BaseModel):
    """Lead 每轮 Team 工具调用的公共决策字段。"""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(description="本轮决策依据（写入审计轨迹）")
    outline: List[str] = Field(default_factory=list, description="3-4 个核心研报章节维度")
    invalidate_evidence_ids: List[str] = Field(default_factory=list, description="需要作废的既有证据 ID（如被中途 Steering 推翻）")
    working_steps: List[LeadTaskStepSchema] = Field(
        default_factory=list,
        description="调研需要 2 步及以上时的工作步骤清单；每轮回写最新状态，单步速答可留空",
    )


class TeamTaskCreateArguments(LeadToolArguments):
    """team_task_create：把调研拆成互不重叠的 Team 任务写入任务板。"""

    subtasks: List[LeadSubtaskSchema] = Field(default_factory=list, description="待派发的子任务列表")


class SpawnSubagentArguments(LeadToolArguments):
    """spawn_subagent：为 Team 任务派发子智能体。"""

    subtasks: List[LeadSubtaskSchema] = Field(default_factory=list, description="本轮派发的子任务列表")
    task_id: str = Field(default="", description="复用已有 Team 任务编号")


class WaitSubagentsArguments(LeadToolArguments):
    """wait_subagents：等待在跑子智能体完成或超时。"""

    timeout_ms: int = Field(default=0, ge=0, description="等待上限（毫秒）；0 表示剩余预算")


class SendSubagentMessageArguments(LeadToolArguments):
    """send_subagent_message：向在跑/待派发子智能体补充要求。"""

    task_id: str = Field(default="", description="目标 Team 任务编号")
    subagent_name: str = Field(default="", description="目标子智能体名称或任务号")
    message: str = Field(default="", description="发给子智能体的原文消息")


class InterruptAgentArguments(LeadToolArguments):
    """interrupt_agent：中断一个跑偏的子智能体。"""

    task_id: str = Field(default="", description="目标 Team 任务编号")
    subagent_name: str = Field(default="", description="目标子智能体名称或任务号")


class CallToolArguments(LeadToolArguments):
    """call_tool：协调员直接调用一次轻量核验工具。"""

    tool_name: str = Field(default="", description="要调用的授权 MCP 工具名")
    query_or_url: str = Field(default="", description="检索词或目标 URL")
    timezone: str | None = Field(default=None, description="读取时间时的 IANA 时区")


class FinalizeReportArguments(LeadToolArguments):
    """finalize_report：基于黑板有效证据收敛生成终审研报。"""


class QuickAnswerArguments(LeadToolArguments):
    """quick_answer：简单问题直接速答，不生成完整研报。"""


class AutonomousAgentState(TypedDict):
    """多智能体系统在状态图之间流转的全局黑板状态（支持并发增量合并）。"""

    job_id: str
    tenant_id: str
    run_version: int
    conversation_id: str
    hook_run_id: str
    user_query: str
    keyword: str

    steering_inbox: Annotated[List[str], operator.add]
    steering_event_ids: Annotated[List[str], operator.add]

    system_status: str
    decision_reason: str
    turn_count: int
    max_turns: int
    max_parallel_subagents: int
    max_subagent_steps: int
    max_coordinator_tool_calls: int
    coordinator_tool_calls: int
    started_at: float
    timeout_seconds: float
    cancelled: bool
    stop_reason: str

    outline: List[str]
    evidence_pool: Annotated[List[EvidenceRecord], operator.add]
    invalidated_evidence_ids: Annotated[List[str], operator.add]

    long_term_memory: List[Dict[str, Any]]
    working_memory: Dict[str, Any]
    compactions: Annotated[List[Dict[str, Any]], operator.add]
    context_stats: Dict[str, Any]

    audit_trail: Annotated[List[Dict[str, Any]], operator.add]
    artifacts: Annotated[List[str], operator.add]
    report: str


__all__ = [
    "AutonomousAgentState",
    "CallToolArguments",
    "FinalizeReportArguments",
    "InterruptAgentArguments",
    "LeadSubtaskSchema",
    "LeadTaskStepSchema",
    "LeadToolArguments",
    "QuickAnswerArguments",
    "SendSubagentMessageArguments",
    "SpawnSubagentArguments",
    "SubagentFindingsSchema",
    "TeamTaskCreateArguments",
    "WaitSubagentsArguments",
]