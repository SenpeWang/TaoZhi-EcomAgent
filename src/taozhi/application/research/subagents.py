"""专职子智能体 ReAct 节点：业务只提供策略，循环与账本复用 Agent Harness。"""
from __future__ import annotations

import json
import os
import time
from contextlib import ExitStack
from typing import Any, Dict, List, Mapping

from taozhi.domain import telemetry

from taozhi.application.agent.contracts import (
    AgentStop,
    AgentTool,
    AssistantMessage,
    text_turn,
    tool_call_turn,
)
from taozhi.application.agent.harness import AgentHarness
from taozhi.application.agent.interfaces import get_agent_session_factory
from taozhi.application.research.mcp_client import MCPClient
from taozhi.domain.ai.types import Context, Tool, ToolCall, UserMessage
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.interfaces.model_runtime import ModelClient, ModelTier, get_model_runtime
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
from .evidence import build_evidence, build_transition, publish_board
from .hooks import RuntimeHooks, get_hooks, is_cancelled
from .orchestration import deserialize_task
from .progress import agent_finished, agent_started, tool_finished, tool_started
from .prompts import RESEARCH_PROMPTS
from taozhi.config import get_settings
from taozhi.application.memory.compression import compact_observations
from taozhi.application.memory.context import token_profile
from taozhi.application.memory.recall import render_long_term
from .task_board import current_task_board
from .schemas import _SubagentStepSchema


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
    """一次子智能体 ReAct 运行的业务策略。

    只负责提示词渲染、结构化决策、工具白名单守卫与观测落盘；turn 数量、预算、
    事件、工具派发和账本统一交给 ``AgentHarness``。
    """

    def __init__(
        self,
        *,
        task: SubagentTaskSpec,
        scope: ResearchScope,
        hooks: RuntimeHooks,
        workspace: Any,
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
        self.role = agent_display_name(task.role)
        self.scope = scope
        self.hooks = hooks
        self.workspace = workspace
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
        self.harness = AgentHarness()
        self.observations: List[Dict[str, Any]] = []
        self.scratch_files: List[str] = []
        self.platform_buckets: Dict[str, List[Dict[str, Any]]] = {"web": [], "sourcing": []}
        self.key_metrics: List[str] = []
        self.final_summary = ""
        self.current_turn = 0

    @property
    def ledger(self):
        """返回本次运行的工具账本。"""
        return self.harness.ledger

    def tools(self) -> tuple[AgentTool, ...]:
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

    def before_turn(self, turn: int) -> AgentStop | None:
        """在每轮开始前检查取消、注入 Lead 干预并校验时间预算。"""
        self.current_turn = turn
        if self.cancel_event is not None and self.cancel_event.is_set():
            self.ledger.note_gap("被 Lead 中断")
            return AgentStop.CANCELLED
        if is_cancelled(self.hooks):
            self.ledger.note_gap("任务中途取消")
            return AgentStop.CANCELLED
        if self.steering_messages:
            for message in list(self.steering_messages):
                self.observations.append({
                    "step": turn, "tool": "lead_message", "parameters": {},
                    "status": "ok", "data_count": 0, "error_reason": "",
                    "preview": f"[Lead 指令] {message}",
                })
            self.steering_messages.clear()
        if self.timeout_seconds > 0 and (time.time() - self.started_at) >= self.timeout_seconds:
            self.ledger.note_gap("达到全局时间预算上限")
            return AgentStop.TIMEOUT
        return None

    def render_context(self, turn: int, messages: tuple[Any, ...]) -> Context:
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
                    "role_name": self.role,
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
        if step_dec is None:
            telemetry.record_diagnostic("workflow.subagent", "fallback", decision_error)
            step_dec = self._fallback_decision()
        if step_dec.action == "finish":
            self.final_summary = (step_dec.findings_summary or "").strip()
            self.key_metrics = [str(metric) for metric in step_dec.key_metrics if metric]
            for gap in step_dec.gaps_or_errors:
                self.ledger.note_gap(str(gap))
            return text_turn(self.final_summary)
        tool_name = (
            step_dec.tool_name or (self.task.suggested_tools[0] if self.task.suggested_tools else "")
        ).strip()
        return tool_call_turn(tool_name, _step_arguments(tool_name, step_dec, self.seed))

    def _fallback_decision(self) -> _SubagentStepSchema:
        """模型决策失败时按已有观测降级：无工具记录先探索，否则收敛。"""
        available = list(self.task.suggested_tools) or [spec["name"] for spec in self.mcp_specs]
        if not self.ledger.executions and available:
            return _SubagentStepSchema(
                action="call_tool", thought="调用可用工具开始探索", tool_name=available[0],
            )
        return _SubagentStepSchema(
            action="finish", thought="已有工具实测观测，收敛当前结果", findings_summary="",
        )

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
        execution = self.ledger.record_outcome(
            ToolOutcome(tool_name=tool_name, status="error", dispatched=False,
                        error_reason=exc.message),
            arguments,
        )
        self.ledger.note_gap(f"{tool_name}(error): {exc.message}")
        self.observations.append({
            "step": self.current_turn, "tool": tool_name, "parameters": arguments,
            "status": "error", "data_count": 0, "error_reason": exc.message, "preview": "",
        })
        del execution

    def run_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """在领域白名单与超时保护下调用 MCP 工具、落盘 Scratch 并采集轨迹。"""
        try:
            with telemetry.node_span("research.authorize_tool", "CHAIN"):
                enforce_tool_allowed(tool_name, self.scope, caller=ToolCaller.RESEARCH_WORKER)
        except Denied as exc:
            self._record_denied(tool_name, arguments, exc)
            return exc.message
        tool_started(self.hooks, self.role, tool_name)
        outcome = self.mcp_client.call_tool(
            tool_name,
            arguments,
            remaining_seconds=self._remaining_seconds(),
            cancel_event=self.hooks.cancel_event,
        )
        self._store_scratch(tool_name, outcome)
        execution = self.ledger.record_outcome(
            outcome, arguments, summary=self._summarize_outcome(tool_name, outcome),
        )
        self._observe(tool_name, arguments, outcome)
        tool_finished(self.hooks, self.role, tool_name, execution.summary)
        return execution.summary

    def _remaining_seconds(self) -> float | None:
        """返回工具调用剩余时间预算。"""
        if self.timeout_seconds <= 0:
            return None
        return self.timeout_seconds - (time.time() - self.started_at)

    def _store_scratch(self, tool_name: str, outcome: ToolOutcome) -> None:
        """把原始工具条目落盘到本次 Agent 专属 scratch。"""
        if tool_name == CLOCK_TOOL or not outcome.items:
            return
        scratch_path = self.workspace.write_scratch(
            f"step_{self.current_turn}_{tool_name}.json",
            json.dumps(outcome.items, ensure_ascii=False, indent=2),
        )
        self.scratch_files.append(str(scratch_path))
        bucket = "sourcing" if tool_name in ("search_1688", "search_amazon") else "web"
        self.platform_buckets[bucket].extend(outcome.items)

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
            self.ledger.note_gap(f"{tool_name} 返回内容触发外部注入警告({','.join(injection_hits)})")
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
            self.ledger.note_gap(f"{tool_name}({outcome.status}): {outcome.error_reason}")

    def synthesize(self) -> None:
        """轮次耗尽未主动交卷时，按真实观测聚合结论摘要。"""
        if self.observations and os.environ.get("ECOM_EVAL_DISABLE_SUMMARY") != "1":
            try:
                system, prompt = RESEARCH_PROMPTS.render(
                    "research.subagent.summary",
                    {
                        "role_name": self.role,
                        "goal": self.task.goal,
                        "observations_json": json.dumps(self.observations, ensure_ascii=False),
                    },
                )
                self.final_summary = self._require_llm().chat(
                    prompt or "",
                    tier=ModelTier.FAST,
                    system=system or "",
                    max_tokens=4096,
                ).strip()
            except Exception as exc:
                telemetry.record_diagnostic("workflow.summary", "fallback", exc)
                self.final_summary = ""
        if not self.final_summary:
            total_items = sum(record.data_count for record in self.ledger.executions
                              if record.name != CLOCK_TOOL)
            self.final_summary = (
                f"[{self.role}] 完成 {len(self.ledger.executions)} 次工具调用，"
                f"累计获取 {total_items} 条原始数据"
                + (f"；存在异常/缺口：{'；'.join(self.ledger.gaps)}" if self.ledger.gaps else "。")
            )


def _evidence_status(executions: list, relevant: list) -> str:
    """按真实工具回执判定证据状态。"""
    has_ok = any(record.status == "ok" and record.data_count > 0 for record in relevant)
    has_err = any(record.failed for record in relevant)
    if has_ok:
        return "ok"
    if has_err:
        return "error"
    return "empty"


def _channel(task: SubagentTaskSpec, executions: list) -> str:
    """按实际工具调用与任务渠道提示判定证据渠道。"""
    sourcing = any(record.name in SOURCING_TOOLS for record in executions)
    if sourcing or task.channel_hint == "sourcing":
        return "sourcing"
    return "web"


def subagent_worker_node(state: Dict[str, Any]) -> Dict[str, Any]:
    """受控 ReAct 子智能体节点：复用 Agent Harness，业务只提供策略与工具。"""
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
    workspace = session.open_agent_workspace(role=task.role)

    react = _SubagentReAct(
        task=task,
        scope=scope,
        hooks=hooks,
        workspace=workspace,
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
        resources.callback(workspace.cleanup)
        react.llm = resources.enter_context(
            get_model_runtime().client(on_attempt=hooks.model_call_observer(task.role))
        )
        agent_started(hooks, react.role, goal=task.goal)
        react.harness.run(
            tools=react.tools(),
            responder=react.decide,
            prompt=f"{task.goal}\n{query}".strip(),
            max_turns=max_steps,
            turn_context=react.render_context,
            before_turn=react.before_turn,
            on_unknown_tool=react.unknown_tool,
        )

        executions = react.ledger.executions
        time_references = [
            record.summary for record in executions
            if record.name == CLOCK_TOOL and record.succeeded
        ]
        source_records = [record for record in executions if record.name != CLOCK_TOOL]
        clock_only = bool(executions) and not source_records
        if clock_only:
            react.final_summary = "、".join(time_references) or "未读取到当前时间。"
            react.key_metrics = []
        elif not react.final_summary:
            react.synthesize()

        elapsed = round(time.perf_counter() - t0, 2)
        channel = "clock" if clock_only else _channel(task, executions)
        status = _evidence_status(executions, source_records or executions)
        agent_finished(hooks, react.role, status, elapsed)

        evidence = build_evidence(
            evidence_id=task.task_id,
            agent_id=workspace.conversation_id,
            role=task.role,
            channel=channel,
            goal=task.goal,
            status=status,
            summary=react.final_summary,
            ledger=react.ledger,
            elapsed=elapsed,
            key_metrics=react.key_metrics,
            platform_items=react.platform_buckets,
            time_references=time_references,
        )
        transition = build_transition(
            agent_id=workspace.conversation_id,
            role=task.role,
            task_id=task.task_id,
            agent_type="subagent",
            state_from=AgentRunState.SPAWNED.value,
            state_to=(
                AgentRunState.COMPLETED.value
                if status != "error"
                else AgentRunState.PARTIAL_OR_FAILED.value
            ),
            decision_reason=rationale,
            ledger=react.ledger,
            elapsed=elapsed,
            scratch_files=react.scratch_files,
        )
        publish_board(
            task_key=task.task_id,
            role=task.role,
            evidence=evidence,
            ledger=react.ledger,
            elapsed=elapsed,
            extra={"model_tier": task.model_tier},
        )
        return {"evidence_pool": [evidence], "audit_trail": [transition]}