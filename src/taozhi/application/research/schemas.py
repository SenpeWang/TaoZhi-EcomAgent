"""市场调研多智能体结构化输出契约与全局黑板状态定义。"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import TypedDict

from taozhi.domain.research import EvidenceRecord


class LeadSubtaskSchema(BaseModel):
    """协调员动态派发子任务的结构化规约。"""

    model_config = ConfigDict(extra="forbid")

    role: Literal[
        "research.market_intelligence",
        "research.sourcing",
        "research.amazon_benchmark",
        "research.generalist",
    ] = Field(
        description="执行角色编号：research.market_intelligence（市场情报）、research.sourcing（1688 采购）、research.amazon_benchmark（亚马逊比价）或 research.generalist（综合调研）"
    )
    goal: str = Field(min_length=1, description="本轮指派给该子智能体的明确、非空调查目标")
    suggested_tools: list[str] = Field(
        default_factory=list,
        description="建议子智能体优先考虑的 MCP 工具名列表（仅作参考，受调研边界白名单约束）",
    )
    seed_queries: list[str] = Field(
        default_factory=list,
        description="建议起步检索关键词或目标 URL 列表；留空时默认回落调研主关键词",
    )
    channel_hint: Literal["web", "sourcing", "auto"] = Field(
        default="auto",
        description="渠道提示：web（全网/文档）、sourcing（1688/Amazon 货源比价）或 auto（由工具调用自动判定）",
    )
    output_format: str = Field(
        default="findings_summary + key_metrics + gaps_or_errors 三段式结论",
        description="期望交付格式",
    )
    source_guidance: str = Field(
        default="优先官方/规格/平台原始页面，保留 URL 与数据时间", description="来源要求"
    )
    boundaries: str = Field(
        default="只覆盖本目标，不重复其他子任务，不补充未授权渠道", description="任务边界"
    )
    expected_evidence: str = Field(default="可核对的来源、关键数字与缺口", description="预期证据")
    model_tier: Literal["fast", "strong"] = Field(
        default="fast",
        description="该子任务使用的模型层级：fast（常规信息采集，默认）或 strong（复杂交叉分析）",
    )
    context_brief: str = Field(
        default="",
        description="Lead 为本子任务压缩后的前置背景、已有关键发现与执行约束简报（避免子智能体重复探索或上下文膨胀）",
    )


class LeadTaskStepSchema(BaseModel):
    """Lead 维护的工作记忆步骤：三态进度与可追溯备注。"""

    model_config = ConfigDict(extra="forbid")

    id: int = Field(ge=1, description="步骤编号，从 1 开始的正整数，服务端按编号去重排序")
    title: str = Field(min_length=1, description="具体可执行的子步骤名称（非空）")
    status: Literal["pending", "in_progress", "completed"] = Field(description="步骤状态")
    notes: str = Field(default="", description="失败尝试、关键结论或避坑记录")


class SubagentFindingsSchema(BaseModel):
    """子智能体基于工具实测的交卷结论。"""

    model_config = ConfigDict(extra="forbid")

    findings_summary: str = Field(
        min_length=1,
        description="基于工具实测结果的客观结论摘要（非空）；若工具失败或无结果也需如实概括",
    )
    key_metrics: list[str] = Field(
        default_factory=list,
        description="从工具结果直接提取的关键数据事实（含价格/起订量/销量/痛点，严禁编造）",
    )
    gaps_or_errors: list[str] = Field(
        default_factory=list,
        description="客观存在的空结果、抓包失败或尚待补充的缺口",
    )


class LeadToolArguments(BaseModel):
    """Lead 每轮 Team 工具调用的公共决策字段。"""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, description="本轮决策依据（非空，写入审计轨迹）")
    outline: list[str] = Field(default_factory=list, description="3-4 个核心研报章节维度")
    invalidate_evidence_ids: list[str] = Field(
        default_factory=list, description="需要作废的既有证据 ID（如被中途 Steering 推翻）"
    )
    working_steps: list[LeadTaskStepSchema] = Field(
        default_factory=list,
        description="调研需要 2 步及以上时的工作步骤清单；每轮回写最新状态，单步速答可留空",
    )


class TeamTaskCreateArguments(LeadToolArguments):
    """team_task_create：把调研拆成互不重叠的 Team 任务写入任务板（本轮不派发）。"""

    subtasks: list[LeadSubtaskSchema] = Field(
        min_length=1,
        description="待写入任务板的互不重叠子任务列表（至少 1 项）；本工具仅登记，本轮不派发执行",
    )


class SpawnSubagentArguments(LeadToolArguments):
    """spawn_subagent：并发派发子智能体波次（默认收集本波次结果，可选 background 异步返回句柄）。"""

    subtasks: list[LeadSubtaskSchema] = Field(
        default_factory=list,
        description="本轮并发派发的新子任务列表；传非空列表时优先按列表派发，留空时配合 task_id 复用任务板已有任务",
    )
    task_id: str = Field(
        default="",
        description="复用任务板已有 Team 任务编号（仅在 subtasks 留空时生效）",
    )
    background: bool = Field(
        default=False,
        description="是否后台异步派发不阻塞等待；默认 False 并发执行本波次并回收结果到黑板，True 时立即返回句柄供后续 send_subagent_message / wait_subagents 编排",
    )


class WaitSubagentsArguments(LeadToolArguments):
    """wait_subagents：等待全部或指定在跑子智能体完成或超时并回收结果。"""

    task_ids: list[str] = Field(
        default_factory=list,
        description="可选，仅等待指定的在跑 task_id 列表；留空表示等待当前所有在跑子智能体",
    )
    timeout_ms: int = Field(
        default=0, ge=0, description="等待上限（毫秒）；0 表示等待至本轮剩余全局时间预算上限"
    )


class SendSubagentMessageArguments(LeadToolArguments):
    """send_subagent_message：向在跑或待派发子智能体补充要求。"""

    task_id: str = Field(
        default="", description="目标 Team 任务编号（优先匹配，与 subagent_name 至少填一项）"
    )
    subagent_name: str = Field(
        default="",
        description="目标子智能体角色编号（如 research.market_intelligence）或任务编号，非中文展示名；与 task_id 至少填一项",
    )
    message: str = Field(min_length=1, description="发给子智能体的非空补充指令原文")

    @model_validator(mode="after")
    def _require_target(self) -> SendSubagentMessageArguments:
        """校验消息目标至少指定 task_id 或 subagent_name。"""
        if not (self.task_id.strip() or self.subagent_name.strip()):
            raise ValueError("task_id 与 subagent_name 至少提供一项")
        return self


class InterruptAgentArguments(LeadToolArguments):
    """interrupt_agent：请求中断一个在跑子智能体。"""

    task_id: str = Field(
        default="", description="目标 Team 任务编号（优先匹配，与 subagent_name 至少填一项）"
    )
    subagent_name: str = Field(
        default="",
        description="目标子智能体角色编号（如 research.market_intelligence）或任务编号，非中文展示名；与 task_id 至少填一项",
    )

    @model_validator(mode="after")
    def _require_target(self) -> InterruptAgentArguments:
        """校验中断目标至少指定 task_id 或 subagent_name。"""
        if not (self.task_id.strip() or self.subagent_name.strip()):
            raise ValueError("task_id 与 subagent_name 至少提供一项")
        return self


class CallToolArguments(LeadToolArguments):
    """call_tool：协调员直接调用一次授权 MCP 工具做轻量核验。"""

    tool_name: str = Field(
        min_length=1,
        description="要调用的授权 MCP 工具名（必须在本轮 MCP 工具目录白名单内）",
    )
    query_or_url: str = Field(
        default="",
        description="便捷单参传递（未传 tool_args 时使用）：按目标工具 schema 自动映射到 url/keyword/query",
    )
    timezone: str | None = Field(
        default=None,
        description="仅调用 get_current_time 且未传 tool_args 时可选的 IANA 时区名（如 Asia/Shanghai、UTC）",
    )
    tool_args: dict[str, Any] = Field(
        default_factory=dict,
        description="结构化参数对象（优先于 query_or_url/timezone）；用于多参数工具调用",
    )


class FinalizeReportArguments(LeadToolArguments):
    """finalize_report：终止工具；黑板至少存在 1 份有效证据时按大纲收敛生成终审研报。"""


class QuickAnswerArguments(LeadToolArguments):
    """quick_answer：终止工具；仅首轮、无有效证据且无动态干预时用于简单问题速答。"""


class AutonomousAgentState(TypedDict):
    """多智能体系统在状态图之间流转的全局黑板状态（支持并发增量合并）。"""

    job_id: str
    tenant_id: str
    run_version: int
    conversation_id: str
    hook_run_id: str
    user_query: str
    keyword: str
    entry_route: str

    steering_inbox: Annotated[list[str], operator.add]
    steering_event_ids: Annotated[list[str], operator.add]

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

    outline: list[str]
    evidence_pool: Annotated[list[EvidenceRecord], operator.add]
    invalidated_evidence_ids: Annotated[list[str], operator.add]

    long_term_memory: list[dict[str, Any]]
    working_memory: dict[str, Any]
    compactions: Annotated[list[dict[str, Any]], operator.add]
    context_stats: dict[str, Any]

    audit_trail: Annotated[list[dict[str, Any]], operator.add]
    artifacts: Annotated[list[str], operator.add]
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
