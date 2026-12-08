"""专职子智能体 ReAct 节点：业务策略复用 Agent 框架的 turn 循环。"""
from __future__ import annotations

import json
import os
import time
from contextlib import ExitStack
from typing import Any, Dict, List, Mapping, Tuple

from taozhi.domain import telemetry

from taozhi.application.agent.runtime import Agent, AgentTool, text_turn, tool_call_turn
from taozhi.application.research.mcp_client import MCPClient
from taozhi.domain.interfaces.mcp import get_mcp_client

from taozhi.domain.ai.types import AssistantMessage, Context, Tool, ToolCall, UserMessage
from taozhi.domain.interfaces.model_runtime import ModelClient, ModelTier, get_model_runtime
from taozhi.application.agent.interfaces import get_agent_session_factory
from taozhi.domain.text_guard import sanitize_tool_preview
from taozhi.domain.tool_result import ToolOutcome
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.errors import Denied
from taozhi.domain.research import (
    CLOCK_TOOL,
    SOURCING_TOOLS,
    AgentRunState,
    ResearchScope,
    SubagentTaskSpec,
    ToolCaller,
    classify_research_scope,
    enforce_tool_allowed,
    tools_for_caller,
)
from .hooks import (
    RuntimeHooks,
    attach_route_delta,
    bump_progress,
    emit_progress,
    get_hooks,
    is_cancelled,
    make_failover_emitter,
)
from .orchestration import deserialize_task
from .prompts import RESEARCH_PROMPTS
from taozhi.config import get_settings
from taozhi.application.memory.compression import compact_observations
from taozhi.application.memory.context import token_profile
from taozhi.application.memory.recall import render_long_term
from .task_board import current_task_board
from .schemas import AuditableAgentTransition, EvidenceRecord, _SubagentStepSchema


def _step_arguments(tool_name: str, decision: _SubagentStepSchema, seed: str) -> dict:
    """将本轮决策转换为对应 MCP 工具的参数。"""
    if tool_name == CLOCK_TOOL:
        return {"timezone": decision.timezone} if decision.timezone is not None else {}
    query = (decision.query_or_url or seed).strip()
    if tool_name == "search_1688":
        return {"keyword": query}
    if tool_name == "fetch_web_page":
        return {"url": query}
    if tool_name == "search_amazon":
        return {"query": query}
    return {"query": query}


class _SubagentReAct:
    """一次子智能体 ReAct 运行的策略与观测账本。

    只负责业务语义：提示词渲染、结构化决策、工具白名单守卫、观测落盘与证据
    聚合；turn 数量、预算、事件与工具派发统一交给 Agent 框架。
    """

    def __init__(
        self,
        *,
        task: SubagentTaskSpec,
        scope: ResearchScope,
        hooks: RuntimeHooks,
        ctx: Any,
        mcp_client: MCPClient,
        mcp_specs: List[Dict[str, Any]],
        keyword: str,
        query: str,
        settings: Any,
        memory_block: str,
        max_steps: int,
        timeout_seconds: float,
        started_at: float,
        cancel_event: Any,
        steering_messages: Any,
    ) -> None:
        """保存本次运行的上下文与账本容器。"""
        self.task = task
        self.scope = scope
        self.hooks = hooks
        self.ctx = ctx
        self.mcp_client = mcp_client
        self.mcp_specs = mcp_specs
        self.keyword = keyword
        self.query = query
        self.settings = settings
        self.memory_block = memory_block
        self.max_steps = max(1, max_steps)
        self.timeout_seconds = timeout_seconds
        self.started_at = started_at
        self.cancel_event = cancel_event
        self.steering_messages = steering_messages
        self.seed = task.seed_queries[0] if task.seed_queries else keyword
        self.llm: ModelClient | None = None
        self.current_turn = 0
        self.observations: List[Dict[str, Any]] = []
        self.tools_records: List[Dict[str, Any]] = []
        self.scratch_files: List[str] = []
        self.platform_buckets: Dict[str, List[Dict[str, Any]]] = {"web": [], "sourcing": []}
        self.gaps: List[str] = []
        self.key_metrics: List[str] = []
        self.final_summary = ""
        self.route_events: List[Dict[str, Any]] = []
        self.last_endpoint = ""

    def tools(self) -> Tuple[AgentTool, ...]:
        """把本次允许的 MCP 工具适配为 Agent 工具目录。"""
        return tuple(
            AgentTool(
                spec=Tool(
                    name=str(spec["name"]),
                    description=str(spec.get("description") or ""),
                    parameters=dict(spec.get("inputSchema") or {}),
                ),
                execute=self._executor(str(spec["name"])),
            )
            for spec in self.mcp_specs
            if spec.get("name")
        )

    def _executor(self, tool_name: str):
        """绑定工具名的执行闭包。"""

        def execute(arguments: Mapping[str, Any]) -> str:
            """执行一次已授权工具调用并返回摘要文本。"""
            return self.run_tool(tool_name, dict(arguments))

        return execute

    def before_turn(self, turn: int) -> str | None:
        """在每轮开始前检查取消、注入 Lead 干预并校验时间预算。"""
        self.current_turn = turn
        if self.cancel_event is not None and self.cancel_event.is_set():
            self.gaps.append("被 Lead 中断")
            return "cancelled"
        if is_cancelled(self.hooks):
            self.gaps.append("任务中途取消")
            return "cancelled"
        if self.steering_messages:
            for message in list(self.steering_messages):
                self.observations.append({
                    "step": turn, "tool": "lead_message", "parameters": {},
                    "status": "ok", "data_count": 0, "error_reason": "",
                    "preview": f"[Lead 指令] {message}",
                })
            self.steering_messages.clear()
        if self.timeout_seconds > 0 and (time.time() - self.started_at) >= self.timeout_seconds:
            self.gaps.append("达到全局时间预算上限")
            return "timeout"
        return None

    def render_context(self, turn: int, messages: Tuple[Any, ...]) -> Context:
        """渲染本轮决策提示词，压缩历史观测并构造模型上下文。"""
        del messages
        with telemetry.node_span("context.prepare_subagent", "CHAIN", {
            "context.observation_count": len(self.observations),
            "context.tool_count": len(self.mcp_specs),
        }) as span:
            queries_seen = [
                str(observation.get("parameters", {}).get("query")
                    or observation.get("parameters", {}).get("keyword") or "")
                for observation in self.observations
                if observation.get("parameters")
            ]
            profile = token_profile(self.settings)
            compaction = compact_observations(
                self.observations,
                budget_tokens=int(self.settings.context_observation_budget_tokens),
                keep_recent=int(self.settings.context_keep_recent_items),
                preview_chars=int(self.settings.context_observation_preview_chars),
                profile=profile,
            )
            if span is not None:
                span.set_attribute("context.compacted_steps", len(compaction.dropped_ids))
                span.set_attribute("context.tokens_after", compaction.tokens_after)
            system, step_prompt = RESEARCH_PROMPTS.render(
                "research.subagent.step",
                {
                    "role_name": agent_display_name(self.task.role),
                    "goal": self.task.goal,
                    "output_format": self.task.output_format,
                    "source_guidance": self.task.source_guidance,
                    "boundaries": self.task.boundaries,
                    "expected_evidence": self.task.expected_evidence,
                    "suggested_tools": list(self.task.suggested_tools),
                    "keyword": self.keyword,
                    "user_query": self.query,
                    "mcp_specs": json.dumps(self.mcp_specs, ensure_ascii=False),
                    "seed_queries": list(self.task.seed_queries),
                    "queries_seen": queries_seen,
                    "step_idx": turn,
                    "max_steps": self.max_steps,
                    "observations_json": json.dumps(compaction.kept, ensure_ascii=False),
                    "observations_digest": compaction.summary,
                    "memory_block": self.memory_block,
                },
            )
            if span is not None:
                span.set_attribute("context.output_chars", len(step_prompt))
        return Context(
            system_prompt=system or "",
            messages=(UserMessage(content=step_prompt),),
        )

    def decide(self, turn: int, context: Context) -> AssistantMessage:
        """决策本轮继续调用工具还是收敛交卷。"""
        del turn
        decision_error = None
        step_dec: _SubagentStepSchema | None = None
        prompt = context.messages[-1].content if context.messages else ""
        with get_model_runtime().route_audit_scope(
            preferred_endpoint_id=self.last_endpoint or None,
            on_failover=make_failover_emitter(self.hooks),
        ) as recorder:
            try:
                raw_step = self._require_llm().chat_json(
                    prompt=prompt,
                    schema=_SubagentStepSchema,
                    tier=ModelTier.STRONG if self.task.model_tier == "strong" else ModelTier.FAST,
                    system=context.system_prompt,
                    retries=2,
                )
                if isinstance(raw_step, _SubagentStepSchema):
                    step_dec = raw_step
                elif isinstance(raw_step, dict) and raw_step.get("action"):
                    step_dec = _SubagentStepSchema.model_validate(raw_step)
            except Exception as exc:
                decision_error = exc
            self.route_events.extend(recorder.snapshot())
            self.last_endpoint = recorder.last_active_endpoint or self.last_endpoint

        if step_dec is None:
            telemetry.record_diagnostic("workflow.subagent", "fallback", decision_error)
            available = list(self.task.suggested_tools) or [spec["name"] for spec in self.mcp_specs]
            if not self.tools_records and available:
                step_dec = _SubagentStepSchema(
                    action="call_tool",
                    thought="调用可用工具开始探索",
                    tool_name=available[0],
                )
            else:
                step_dec = _SubagentStepSchema(
                    action="finish",
                    thought="已有工具实测观测，收敛当前结果",
                    findings_summary="",
                )
        if step_dec.action == "finish":
            self.final_summary = (step_dec.findings_summary or "").strip()
            self.key_metrics = [str(metric) for metric in step_dec.key_metrics if metric]
            self.gaps.extend(str(gap) for gap in step_dec.gaps_or_errors if gap)
            return text_turn(self.final_summary)
        tool_name = (
            step_dec.tool_name or (self.task.suggested_tools[0] if self.task.suggested_tools else "")
        ).strip()
        return tool_call_turn(tool_name, _step_arguments(tool_name, step_dec, self.seed))

    def _require_llm(self) -> ModelClient:
        """返回本次运行打开的模型客户端。"""
        if self.llm is None:
            raise RuntimeError("子智能体模型客户端未初始化")
        return self.llm

    def unknown_tool(self, call: ToolCall) -> str:
        """记录被领域白名单拒绝的工具调用并返回拒绝原因。"""
        try:
            enforce_tool_allowed(call.name, self.scope, caller=ToolCaller.RESEARCH_WORKER)
        except Denied as exc:
            self._record_denied(call.name, dict(call.arguments), exc)
            return exc.message
        exc = Denied(f"工具 {call.name} 未注册，已被拒绝执行", "UNKNOWN_TOOL", 403)
        self._record_denied(call.name, dict(call.arguments), exc)
        return exc.message

    def _record_denied(self, tool_name: str, arguments: Dict[str, Any], exc: Denied) -> None:
        """登记一次未派发的拒绝记录与观测。"""
        self.tools_records.append({
            "tool_name": tool_name,
            "parameters": arguments,
            "dispatched": False,
            "status": "error",
            "result_summary": exc.message,
            "data_count": 0,
            "elapsed": 0.0,
        })
        self.observations.append({
            "step": self.current_turn, "tool": tool_name, "parameters": arguments,
            "status": "error", "data_count": 0, "error_reason": exc.message, "preview": "",
        })
        self.gaps.append(f"{tool_name}(error): {exc.message}")

    def run_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """在领域白名单与超时保护下调用 MCP 工具、落盘 Scratch 并采集轨迹。"""
        try:
            with telemetry.node_span("research.authorize_tool", "CHAIN"):
                enforce_tool_allowed(tool_name, self.scope, caller=ToolCaller.RESEARCH_WORKER)
        except Denied as exc:
            self._record_denied(tool_name, arguments, exc)
            return exc.message
        bump_progress(
            self.hooks, 5, 70,
            f"[tool_execution_start] [{agent_display_name(self.task.role)}] 调用工具 {tool_name}",
        )
        outcome = self.mcp_client.call_tool(
            tool_name,
            arguments,
            remaining_seconds=self._remaining_seconds(),
            cancel_event=self.hooks.cancel_event,
        )
        if tool_name != CLOCK_TOOL and outcome.items:
            scratch_path = self.ctx.write_scratch(
                f"step_{self.current_turn}_{tool_name}.json",
                json.dumps(outcome.items, ensure_ascii=False, indent=2),
            )
            self.scratch_files.append(str(scratch_path))
            if tool_name in ("search_1688", "search_amazon"):
                self.platform_buckets["sourcing"].extend(outcome.items)
            else:
                self.platform_buckets["web"].extend(outcome.items)
        summary = self._summarize_outcome(tool_name, outcome)
        self.tools_records.append({
            "tool_name": tool_name,
            "parameters": arguments,
            "dispatched": outcome.dispatched,
            "status": outcome.status,
            "result_summary": summary,
            "data_count": outcome.data_count,
            "elapsed": outcome.elapsed,
        })
        self._observe(tool_name, arguments, outcome)
        bump_progress(
            self.hooks, 8, 75,
            f"[tool_execution_end] [{agent_display_name(self.task.role)}] {tool_name} 采集完成 · {summary}",
        )
        return summary

    def _remaining_seconds(self) -> float | None:
        """返回工具调用剩余时间预算。"""
        if self.timeout_seconds <= 0:
            return None
        return self.timeout_seconds - (time.time() - self.started_at)

    @staticmethod
    def _summarize_outcome(tool_name: str, outcome: ToolOutcome) -> str:
        """生成工具回执的单行摘要。"""
        if outcome.status != "ok":
            return f"状态={outcome.status}: {outcome.error_reason or '无匹配数据'}"
        if tool_name == CLOCK_TOOL:
            reading = outcome.items[0]
            return f"{reading['current_time']} ({reading['timezone']})"
        return f"提取 {outcome.data_count} 条结果 (耗时 {outcome.elapsed}s)"

    def _observe(self, tool_name: str, arguments: Dict[str, Any], outcome: ToolOutcome) -> None:
        """净化外部预览并写入本轮观测与缺口账本。"""
        preview = outcome.text_preview
        preview_cap = int(self.settings.context_observation_preview_chars)
        if len(preview) > preview_cap:
            with telemetry.node_span(
                "context.trim_observation", "CHAIN", {"context.input_chars": len(preview)}
            ) as span:
                preview = preview[:preview_cap]
                if span is not None:
                    span.set_attribute("context.output_chars", len(preview))
        cleaned_preview, injection_hits = sanitize_tool_preview(preview)
        if injection_hits:
            self.gaps.append(f"{tool_name} 返回内容触发外部注入警告({','.join(injection_hits)})")
        self.observations.append({
            "step": self.current_turn,
            "tool": tool_name,
            "parameters": arguments,
            "status": outcome.status,
            "data_count": outcome.data_count,
            "error_reason": outcome.error_reason,
            "preview": cleaned_preview,
        })
        if outcome.status in ("error", "timeout", "cancelled") and outcome.error_reason:
            self.gaps.append(f"{tool_name}({outcome.status}): {outcome.error_reason}")

    def synthesize(self) -> None:
        """轮次耗尽未主动交卷时，按真实观测聚合结论摘要。"""
        if self.observations:
            with get_model_runtime().route_audit_scope(
                preferred_endpoint_id=self.last_endpoint or None,
                on_failover=make_failover_emitter(self.hooks),
            ) as recorder:
                summary = ""
                if os.environ.get("ECOM_EVAL_DISABLE_SUMMARY") != "1":
                    try:
                        system, synth_prompt = RESEARCH_PROMPTS.render(
                            "research.subagent.summary",
                            {
                                "role_name": agent_display_name(self.task.role),
                                "goal": self.task.goal,
                                "observations_json": json.dumps(self.observations, ensure_ascii=False),
                            },
                        )
                        summary = self._require_llm().chat(
                            synth_prompt or "",
                            tier=ModelTier.FAST,
                            system=system or "",
                            max_tokens=4096,
                        ).strip()
                    except Exception as exc:
                        telemetry.record_diagnostic("workflow.summary", "fallback", exc)
                        summary = ""
                self.route_events.extend(recorder.snapshot())
                if recorder.last_active_endpoint:
                    self.last_endpoint = recorder.last_active_endpoint
            self.final_summary = summary
        if not self.final_summary:
            total_items = sum(record["data_count"] for record in self.tools_records
                              if record["tool_name"] != CLOCK_TOOL)
            self.final_summary = (
                f"[{agent_display_name(self.task.role)}] 完成 {len(self.tools_records)} 次工具调用，"
                f"累计获取 {total_items} 条原始数据"
                + (f"；存在异常/缺口：{'；'.join(self.gaps)}" if self.gaps else "。")
            )


def subagent_worker_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """受控 ReAct 子智能体节点：复用 Agent turn 循环，业务只提供策略与工具。"""
    task = deserialize_task(state["current_task"])
    hooks = get_hooks(state.get("hook_run_id", ""))
    query = str(state.get("user_query") or "")
    keyword = str(state.get("keyword") or "")
    steering = list(state.get("steering_inbox") or [])
    started_at = float(state.get("started_at") or time.time())
    board = current_task_board()
    if board is not None:
        board.start(task.task_id, task.role)
    timeout_seconds = float(state.get("timeout_seconds") or 180.0)
    max_steps = max(1, int(state.get("max_subagent_steps") or 3))
    rationale = str(state.get("decision_reason") or "")

    scope = classify_research_scope(query, steering)
    settings = get_settings()
    memory_block = render_long_term(
        state["long_term_memory"],
        max_chars=int(settings.memory_context_budget_tokens),
    )
    mcp_client = get_mcp_client()
    mcp_specs = mcp_client.list_tool_specs(tools_for_caller(ToolCaller.RESEARCH_WORKER, scope))
    session = get_agent_session_factory().create(conversation_id=task.task_id)
    ctx = session.open_agent_workspace(role=task.role)

    react = _SubagentReAct(
        task=task,
        scope=scope,
        hooks=hooks,
        ctx=ctx,
        mcp_client=mcp_client,
        mcp_specs=mcp_specs,
        keyword=keyword,
        query=query,
        settings=settings,
        memory_block=memory_block,
        max_steps=max_steps,
        timeout_seconds=timeout_seconds,
        started_at=started_at,
        cancel_event=state.get("cancel_event"),
        steering_messages=state.get("steering_messages"),
    )
    t0 = time.perf_counter()
    with ExitStack() as resources:
        resources.callback(ctx.cleanup)
        react.llm = resources.enter_context(
            get_model_runtime().client(on_attempt=hooks.model_call_observer(task.role))
        )
        emit_progress(hooks, f"[agent_start] 启动「{agent_display_name(task.role)}」· 目标：{task.goal}")
        agent = Agent(
            tools=react.tools(),
            responder=react.decide,
            turn_context=react.render_context,
            before_turn=react.before_turn,
            on_unknown_tool=react.unknown_tool,
            max_turns=max_steps,
        )
        agent.prompt(f"{task.goal}\n{query}".strip())

        time_references = [
            record["result_summary"] for record in react.tools_records
            if record["tool_name"] == CLOCK_TOOL and record["status"] == "ok"
        ]
        source_records = [record for record in react.tools_records if record["tool_name"] != CLOCK_TOOL]
        clock_only = bool(react.tools_records) and not source_records
        if clock_only:
            react.final_summary = "、".join(time_references) or "未读取到当前时间。"
            react.key_metrics = []
        elif not react.final_summary:
            react.synthesize()

        elapsed = round(time.perf_counter() - t0, 2)
        channel = (
            "sourcing"
            if any(record["tool_name"] in SOURCING_TOOLS for record in react.tools_records)
            or task.channel_hint == "sourcing"
            else "web"
        )
        if clock_only:
            channel = "clock"
        relevant = source_records or react.tools_records
        has_ok = any(record["status"] == "ok" and record["data_count"] > 0 for record in relevant)
        has_err = any(record["status"] in ("error", "timeout", "cancelled") for record in relevant)
        evidence_status = "ok" if has_ok else ("error" if has_err else "empty")
        emit_progress(
            hooks,
            f"[agent_end] 「{agent_display_name(task.role)}」完成阶段分析 · "
            f"状态：{evidence_status}（耗时 {elapsed}s）",
        )

        transition: AuditableAgentTransition = {
            "agent_id": ctx.conversation_id,
            "role": task.role,
            "task_id": task.task_id,
            "agent_type": "subagent",
            "state_from": AgentRunState.SPAWNED.value,
            "state_to": (
                AgentRunState.COMPLETED.value
                if evidence_status != "error"
                else AgentRunState.PARTIAL_OR_FAILED.value
            ),
            "decision_reason": rationale,
            "tools": react.tools_records,
            "elapsed": elapsed,
            "scratch_files": react.scratch_files,
        }
        tool_counts: Dict[str, int] = {}
        for record in react.tools_records:
            tool_name = record["tool_name"]
            tool_counts[tool_name] = tool_counts.get(tool_name, 0) + 1

        evidence: EvidenceRecord = {
            "evidence_id": task.task_id,
            "agent_id": ctx.conversation_id,
            "role": task.role,
            "channel": channel,
            "goal": task.goal,
            "status": evidence_status,
            "summary": sanitize_tool_preview(react.final_summary)[0],
            "key_metrics": react.key_metrics,
            "gaps_or_errors": react.gaps,
            "platform_items": {
                key: value[:20] for key, value in react.platform_buckets.items() if value
            },
            "time_references": time_references,
            "tool_counts": tool_counts,
            "elapsed": elapsed,
        }
        if board is not None:
            board_result = {
                "task_id": task.task_id,
                "role": task.role,
                "status": evidence_status,
                "summary": evidence["summary"],
                "evidence_ids": [evidence["evidence_id"]],
                "tool_records": react.tools_records,
                "gaps": react.gaps,
                "elapsed": elapsed,
                "model_tier": task.model_tier,
            }
            if evidence_status == "error":
                board.fail(task.task_id, "；".join(react.gaps) or "worker failed", board_result)
            else:
                board.complete(task.task_id, board_result)
        return attach_route_delta(
            {"evidence_pool": [evidence], "audit_trail": [transition]},
            react.route_events,
            react.last_endpoint,
        )