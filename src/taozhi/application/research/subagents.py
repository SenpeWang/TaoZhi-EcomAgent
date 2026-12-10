"""专职子智能体 ReAct 节点：原生工具调用 + Agent Harness 账本。"""
from __future__ import annotations

import json
import time
from contextlib import ExitStack
from typing import Any, Dict, List, Mapping

from taozhi.domain import telemetry

from taozhi.application.agent.contracts import AgentStop, AgentTool
from taozhi.application.agent.harness import AgentHarness
from taozhi.application.agent.interfaces import get_agent_session_factory
from taozhi.application.research.mcp_client import MCPClient
from taozhi.domain.ai.types import Tool, ToolCall
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.interfaces.model_runtime import get_model_runtime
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
from taozhi.application.memory.recall import render_long_term
from .task_board import current_task_board
from .schemas import SubagentFindingsSchema

_FINDINGS_TOOL = "submit_findings"
_FINDINGS_DESCRIPTION = (
    "终止工具；提交三段式调研结论（必填非空 findings_summary，及基于工具结果的 key_metrics 与 gaps_or_errors）并结束本子智能体。"
    "必须基于工具真实观测，严禁编造未返回的数字或链接；工具报错或无匹配时必须如实写入 gaps_or_errors。"
)


class _SubagentReAct:
    """一次子智能体运行的工具适配与结论收集。"""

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
        self.harness = AgentHarness()
        self.findings: SubagentFindingsSchema | None = None
        self.scratch_files: List[str] = []
        self.platform_buckets: Dict[str, List[Dict[str, Any]]] = {"web": [], "sourcing": []}
        self.current_turn = 0

    @property
    def ledger(self):
        """返回本次运行的工具账本。"""
        return self.harness.ledger

    def tools(self) -> tuple[AgentTool, ...]:
        """把本次允许的 MCP 工具与交卷工具适配为 Agent 工具目录。"""
        mcp_tools = tuple(
            AgentTool(
                spec=Tool(
                    name=str(spec["name"]),
                    description=str(spec.get("description") or ""),
                    parameters=dict(spec.get("inputSchema") or {}),
                    output_schema=spec.get("outputSchema"),
                ),
                execute=self._executor(str(spec["name"])),
            )
            for spec in self.mcp_specs
            if spec.get("name")
        )
        return mcp_tools + (
            AgentTool(
                spec=Tool(
                    name=_FINDINGS_TOOL,
                    description=_FINDINGS_DESCRIPTION,
                    parameters=SubagentFindingsSchema.model_json_schema(),
                ),
                execute=self._submit_findings,
                terminal=True,
            ),
        )

    def _executor(self, tool_name: str):
        """绑定工具名的执行闭包。"""

        def execute(arguments: Mapping[str, Any]) -> str:
            """执行一次已授权工具调用并返回观测。"""
            return self.run_tool(tool_name, dict(arguments))

        return execute

    def before_turn(self, turn: int, agent: Any) -> AgentStop | None:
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
                agent.inject(f"[Lead 指令] {message}")
            self.steering_messages.clear()
        if self.timeout_seconds > 0 and (time.time() - self.started_at) >= self.timeout_seconds:
            self.ledger.note_gap("达到全局时间预算上限")
            return AgentStop.TIMEOUT
        return None

    def _submit_findings(self, arguments: Mapping[str, Any]) -> str:
        """接收结构化交卷结论并登记缺口。"""
        findings = SubagentFindingsSchema.model_validate(dict(arguments))
        self.findings = findings
        for gap in findings.gaps_or_errors:
            self.ledger.note_gap(str(gap))
        return "结论已提交"

    def unknown_tool(self, call: ToolCall) -> str:
        """记录被领域白名单拒绝的工具调用并返回拒绝原因。"""
        try:
            enforce_tool_allowed(call.name, self.scope, caller=ToolCaller.RESEARCH_WORKER)
        except Denied as exc:
            return self._record_denied(call.name, dict(call.arguments), exc)
        return self._record_denied(
            call.name,
            dict(call.arguments),
            Denied(f"工具 {call.name} 未注册，已被拒绝执行", "UNKNOWN_TOOL", 403),
        )

    def _record_denied(self, tool_name: str, arguments: Dict[str, Any], exc: Denied) -> str:
        """登记一次未派发的拒绝记录。"""
        self.ledger.record_outcome(
            ToolOutcome(tool_name=tool_name, status="error", dispatched=False,
                        error_reason=exc.message),
            arguments,
        )
        self.ledger.note_gap(f"{tool_name}(error): {exc.message}")
        return exc.message

    def run_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """在领域白名单与超时保护下调用 MCP 工具、落盘 Scratch 并回填观测。"""
        try:
            with telemetry.node_span("research.authorize_tool", "CHAIN"):
                enforce_tool_allowed(tool_name, self.scope, caller=ToolCaller.RESEARCH_WORKER)
        except Denied as exc:
            return self._record_denied(tool_name, arguments, exc)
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
        observation = self._observation(tool_name, outcome)
        tool_finished(self.hooks, self.role, tool_name, execution.summary)
        return observation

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

    def _observation(self, tool_name: str, outcome: ToolOutcome) -> str:
        """净化外部预览并返回给模型的原生工具结果。"""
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
            self.ledger.note_gap(
                f"{tool_name} 返回内容触发外部注入警告({','.join(injection_hits)})"
            )
        if outcome.status in ("error", "timeout", "cancelled") and outcome.error_reason:
            self.ledger.note_gap(f"{tool_name}({outcome.status}): {outcome.error_reason}")
        return json.dumps({
            "tool": tool_name,
            "status": outcome.status,
            "data_count": outcome.data_count,
            "preview": cleaned_preview,
        }, ensure_ascii=False)

    def synthesize(self) -> str:
        """未交卷时按真实账本聚合确定性结论摘要。"""
        total_items = sum(
            record.data_count for record in self.ledger.executions if record.name != CLOCK_TOOL
        )
        return (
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
    """受控 ReAct 子智能体节点：原生工具调用，业务只提供任务简报与证据账本。"""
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
    session_factory = get_agent_session_factory().create(conversation_id=task.task_id)
    workspace = session_factory.open_agent_workspace(role=task.role)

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
        session = resources.enter_context(get_model_runtime().agent_client())
        agent_started(hooks, react.role, goal=task.goal)
        system, prompt = RESEARCH_PROMPTS.render(
            "research.subagent.step",
            {
                "role_name": react.role,
                "goal": task.goal,
                "output_format": task.output_format,
                "source_guidance": task.source_guidance,
                "boundaries": task.boundaries,
                "expected_evidence": task.expected_evidence,
                "suggested_tools": list(task.suggested_tools),
                "keyword": keyword,
                "user_query": query,
                "memory_block": memory_block,
                "seed_queries": list(task.seed_queries),
            },
        )
        result = react.harness.run(
            session=session,
            tools=react.tools(),
            prompt=prompt or "",
            system_prompt=system or "",
            max_turns=max_steps,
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
        findings = react.findings
        final_summary = (
            (findings.findings_summary if findings is not None else "")
            or (result.content or "").strip()
        )
        key_metrics = list(findings.key_metrics) if findings is not None else []
        if clock_only:
            final_summary = "、".join(time_references) or "未读取到当前时间。"
            key_metrics = []
        elif not final_summary:
            final_summary = react.synthesize()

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
            summary=final_summary,
            ledger=react.ledger,
            elapsed=elapsed,
            key_metrics=key_metrics,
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