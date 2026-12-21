"""专职子智能体 ReAct 节点：原生工具调用 + Agent Harness 账本。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from contextlib import ExitStack
from typing import Any

from taozhi.config import get_settings
from taozhi.domain import telemetry
from taozhi.domain.agent.contracts import AgentStop, AgentTool
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.ai.types import Tool, ToolCall
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.agent_runtime import get_agent_runtime
from taozhi.domain.interfaces.mcp import MCPClient, get_mcp_client
from taozhi.domain.interfaces.memory import get_memory_system
from taozhi.domain.interfaces.model_runtime import get_model_runtime
from taozhi.domain.research import (
    CLOCK_TOOL,
    SOURCING_TOOLS,
    AgentRunState,
    ResearchScope,
    StepArtifact,
    SubagentTaskSpec,
    ToolCaller,
    classify_research_scope,
    enforce_tool_allowed,
    step_signature,
    tools_for_caller,
)
from taozhi.domain.text_guard import sanitize_tool_preview
from taozhi.domain.tool_context import use_mission_tool_cache, use_workspace_root
from taozhi.domain.tool_result import ToolOutcome

from .evidence import build_evidence, build_transition, publish_board
from .hooks import RuntimeHooks, get_hooks, is_cancelled
from .orchestration import deserialize_task
from .progress import agent_finished, agent_started, tool_finished, tool_started
from .prompts import RESEARCH_PROMPTS
from .schemas import SubagentFindingsSchema
from .task_board import current_task_board

_FINDINGS_TOOL = "submit_findings"
_FINDINGS_DESCRIPTION = (
    "终止工具；提交三段式调研结论（必填非空 findings_summary，及基于工具结果的 key_metrics 与 gaps_or_errors）并结束本子智能体。"
    "必须基于工具真实观测，严禁编造未返回的数字或链接；工具报错或无匹配时必须如实写入 gaps_or_errors。"
)
_PEER_NOTE_SCHEMA = {
    "type": "object",
    "properties": {
        "recipient": {"type": "string", "description": "接收方 task_id、角色或 *（全组广播）"},
        "topic": {"type": "string", "description": "协同主题，如 price_band / supplier / risk"},
        "summary": {"type": "string", "description": "已核实关键结论摘要（供同组避免重复采集）"},
        "artifact_name": {"type": "string", "description": "可选，将明细同步写入共享工作区文件名"},
        "artifact_content": {
            "type": "string",
            "description": "可选，写入共享工作区的文本/JSON 正文",
        },
    },
    "required": ["topic", "summary"],
}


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
        mcp_specs: list[dict[str, Any]],
        keyword: str,
        query: str,
        settings: Any,
        timeout_seconds: float,
        started_at: float,
        cancel_event: Any,
        steering_messages: Any,
        steering_lock: threading.Lock | None = None,
        mission_bus: Any = None,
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
        self.timeout_seconds = timeout_seconds
        self.started_at = started_at
        self.cancel_event = cancel_event
        self.steering_messages = steering_messages
        self._steering_lock = steering_lock or threading.Lock()
        self.mission_bus = mission_bus
        self._seen_inbox_ids: set[str] = set()
        self.harness = get_agent_runtime().create_harness()
        self.findings: SubagentFindingsSchema | None = None
        self.scratch_files: list[str] = []
        self._scratch_seq = 0
        self.platform_buckets: dict[str, list[dict[str, Any]]] = {"web": [], "sourcing": []}
        self.current_turn = 0

    @property
    def ledger(self):
        """返回本次运行的工具账本。"""
        return self.harness.ledger

    def _post_peer_note(self, arguments: Mapping[str, Any]) -> str:
        """向 MissionBus 发布协作者笔记或写入共享工作区工件。"""
        if self.mission_bus is None:
            return "当前未启用多智能体协同总线。"
        topic = str(arguments.get("topic") or "").strip()
        summary = str(arguments.get("summary") or "").strip()
        if not topic or not summary:
            raise ValueError("post_peer_note 需要非空 topic 与 summary")
        artifact_path = ""
        art_name = str(arguments.get("artifact_name") or "").strip()
        art_content = str(arguments.get("artifact_content") or "")
        if art_name and art_content:
            written = self.mission_bus.write_shared_artifact(art_name, art_content)
            artifact_path = f"artifacts/{written.name}"
        msg = self.mission_bus.post(
            sender=self.task.task_id,
            recipient=str(arguments.get("recipient") or "*"),
            kind="note",
            topic=topic,
            summary=summary,
            artifact_path=artifact_path,
        )
        return f"已发送协作者笔记（{msg.message_id}）" + (
            f"，并共享工件 {artifact_path}" if artifact_path else ""
        )

    def tools(self) -> tuple[AgentTool, ...]:
        """把本次允许的 MCP 工具、协同通信工具与交卷工具适配为 Agent 工具目录。"""
        mcp_tools = tuple(
            AgentTool(
                spec=Tool(
                    name=str(spec["name"]),
                    description=str(spec.get("description") or ""),
                    parameters=dict(spec.get("inputSchema") or {}),
                    output_schema=spec.get("outputSchema"),
                ),
                execute=self._executor(str(spec["name"])),
                read_only=bool((spec.get("annotations") or {}).get("readOnlyHint", False)),
            )
            for spec in self.mcp_specs
            if spec.get("name")
        )
        extra_tools: tuple[AgentTool, ...] = ()
        if self.mission_bus is not None:
            has_read_art = any(
                spec.get("name") == "read_workspace_artifact" for spec in self.mcp_specs
            )
            collab = [
                AgentTool(
                    spec=Tool(
                        name="post_peer_note",
                        description="向同级调研子智能体发送或广播已核实关键结论（并可选写入共享工件），减少重复检索。",
                        parameters=_PEER_NOTE_SCHEMA,
                    ),
                    execute=self._post_peer_note,
                )
            ]
            if not has_read_art and "read_workspace_artifact" in self.scope.allowed_tools:
                art_specs = self.mcp_client.list_tool_specs(["read_workspace_artifact"])
                if art_specs:
                    art_spec = art_specs[0]
                    collab.append(
                        AgentTool(
                            spec=Tool(
                                name="read_workspace_artifact",
                                description=str(art_spec.get("description") or ""),
                                parameters=dict(art_spec.get("inputSchema") or {}),
                                output_schema=art_spec.get("outputSchema"),
                            ),
                            execute=self._executor("read_workspace_artifact"),
                            read_only=bool(
                                (art_spec.get("annotations") or {}).get("readOnlyHint", True)
                            ),
                        )
                    )
            extra_tools = tuple(collab)
        return (
            mcp_tools
            + extra_tools
            + (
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
        if self.steering_messages is not None:
            with self._steering_lock:
                pending = list(self.steering_messages)
                self.steering_messages.clear()
            for message in pending:
                agent.inject(f"[Lead 指令] {message}")
        if self.mission_bus is not None:
            for msg in self.mission_bus.read_inbox(self.task.task_id, role=self.task.role):
                if msg.message_id not in self._seen_inbox_ids:
                    self._seen_inbox_ids.add(msg.message_id)
                    art = f" (工件: {msg.artifact_path})" if msg.artifact_path else ""
                    agent.inject(f"[同行消息 {msg.sender}][{msg.topic}] {msg.summary}{art}")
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

    def _record_denied(self, tool_name: str, arguments: dict[str, Any], exc: Denied) -> str:
        """登记一次未派发的拒绝记录。"""
        self.ledger.record_outcome(
            ToolOutcome(
                tool_name=tool_name, status="error", dispatched=False, error_reason=exc.message
            ),
            arguments,
        )
        self.ledger.note_gap(f"{tool_name}(error): {exc.message}")
        return exc.message

    def run_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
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
            cancel_event=self.cancel_event or self.hooks.cancel_event,
        )
        self._store_scratch(tool_name, outcome)
        execution = self.ledger.record_outcome(
            outcome,
            arguments,
            summary=self._summarize_outcome(tool_name, outcome),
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
        self._scratch_seq += 1
        scratch_path = self.workspace.write_scratch(
            f"step_{self.current_turn}_{self._scratch_seq}_{tool_name}.json",
            json.dumps(outcome.items, ensure_ascii=False, indent=2),
        )
        self.scratch_files.append(str(scratch_path))
        bucket = "sourcing" if tool_name in SOURCING_TOOLS else "web"
        self.platform_buckets[bucket].extend(outcome.items)

    @staticmethod
    def _summarize_outcome(tool_name: str, outcome: ToolOutcome) -> str:
        """生成工具回执的单行摘要。"""
        if outcome.status != "ok":
            return f"状态={outcome.status}: {outcome.error_reason or '无匹配数据'}"
        if tool_name == CLOCK_TOOL and outcome.items:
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
        return json.dumps(
            {
                "tool": tool_name,
                "status": outcome.status,
                "data_count": outcome.data_count,
                "preview": cleaned_preview,
            },
            ensure_ascii=False,
        )

    def synthesize(self) -> tuple[str, list[str]]:
        """未交卷时按真实工具账本与采集条目聚合带出处的确定性摘要与指标。"""
        total_items = sum(
            record.data_count for record in self.ledger.executions if record.name != CLOCK_TOOL
        )
        highlights: list[str] = []
        fallback_metrics: list[str] = []
        for bucket_name in ("sourcing", "web"):
            for item in self.platform_buckets.get(bucket_name) or []:
                if not isinstance(item, dict) or len(highlights) >= 5:
                    continue
                title = str(
                    item.get("title") or item.get("name") or item.get("sku_id") or ""
                ).strip()
                url = str(
                    item.get("url") or item.get("offer_url") or item.get("source_url") or ""
                ).strip()
                price = item.get("price") or item.get("min_price") or item.get("price_minor")
                snippet = str(item.get("snippet") or item.get("summary") or "").strip()[:140]
                label = " / ".join(
                    p
                    for p in (title, f"价格={price}" if price is not None else "", url, snippet)
                    if p
                )
                if label:
                    highlights.append(label)
                if price is not None and title and len(fallback_metrics) < 6:
                    fallback_metrics.append(f"{title}: {price}")
        base = f"[{self.role}] 完成 {len(self.ledger.executions)} 次工具调用，累计获取 {total_items} 条原始数据。"
        if highlights:
            base += "\n实测采集要点：\n" + "\n".join(f"- {h}" for h in highlights)
        if self.ledger.gaps:
            base += f"\n异常/缺口：{'；'.join(self.ledger.gaps)}"
        return base, fallback_metrics


def _evidence_status(relevant: list) -> str:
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


def subagent_worker_node(state: dict[str, Any]) -> dict[str, Any]:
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
    signature = step_signature(
        role=task.role,
        goal=task.goal,
        seed_queries=task.seed_queries,
        channel_hint=task.channel_hint,
        allowed_tools=tools_for_caller(ToolCaller.RESEARCH_WORKER, scope),
        context_brief=task.context_brief,
    )
    if board is not None:
        cached = board.find_completed_artifact(signature)
        if cached is not None and cached.evidence.get("status") != "error":
            display_role = agent_display_name(task.role)
            agent_started(hooks, display_role, goal=task.goal)
            reused_evidence = {**cached.evidence, "evidence_id": task.task_id}
            reused_transition = {
                **cached.transition,
                "task_id": task.task_id,
                "decision_reason": (
                    f"[artifact_reuse:{signature[:12]}] 复用已完成步骤工件，跳过重复执行"
                ),
                "elapsed": 0.0,
            }
            reused_artifact = StepArtifact(
                signature=signature,
                task_id=task.task_id,
                role=task.role,
                goal=task.goal,
                seed_queries=task.seed_queries,
                context_brief=task.context_brief,
                evidence=reused_evidence,
                transition=reused_transition,
                metadata={**cached.metadata, "reused_from_task_id": cached.task_id},
            )
            board.complete(
                task.task_id,
                {
                    "task_id": task.task_id,
                    "role": task.role,
                    "status": reused_evidence.get("status", "ok"),
                    "summary": reused_evidence.get("summary", ""),
                    "evidence_ids": [task.task_id],
                    "tool_records": list(reused_transition.get("tools") or []),
                    "gaps": list(reused_evidence.get("gaps_or_errors") or []),
                    "elapsed": 0.0,
                    "model_tier": task.model_tier,
                    "step_signature": signature,
                    "reused_from_artifact": True,
                    "step_artifact": reused_artifact.to_dict(),
                },
            )
            agent_finished(hooks, display_role, str(reused_evidence.get("status", "ok")), 0.0)
            return {"evidence_pool": [reused_evidence], "audit_trail": [reused_transition]}
    settings = get_settings()
    memory = get_memory_system()
    profile = memory.token_profile(settings)
    max_memory_chars = int(settings.memory_context_budget_tokens / max(profile.cjk_weight, 0.01))
    memory_block = memory.render_long_term(
        state["long_term_memory"],
        max_chars=max_memory_chars,
    )
    mission_bus = state.get("mission_bus")
    mcp_client = get_mcp_client()
    mcp_specs = mcp_client.list_tool_specs(tools_for_caller(ToolCaller.RESEARCH_WORKER, scope))
    session_factory = get_agent_runtime().create_session(
        conversation_id=task.task_id,
        tenant_id=str(state.get("tenant_id") or "default"),
    )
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
        timeout_seconds=timeout_seconds,
        started_at=started_at,
        cancel_event=state.get("cancel_event"),
        steering_messages=state.get("steering_messages"),
        steering_lock=state.get("steering_lock"),
        mission_bus=mission_bus,
    )
    t0 = time.perf_counter()
    with ExitStack() as resources:
        resources.callback(workspace.cleanup)
        if mission_bus is not None:
            resources.enter_context(use_mission_tool_cache(mission_bus.tool_cache))
            resources.enter_context(use_workspace_root(mission_bus.workspace_root))
        session = resources.enter_context(
            get_model_runtime().agent_client(
                tier=task.model_tier,
                on_attempt=hooks.model_call_observer(task.role),
            )
        )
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
        peer_digest = (
            mission_bus.peer_digest(exclude_sender=task.task_id) if mission_bus is not None else ""
        )
        rendered_prompt = prompt or ""
        if task.context_brief:
            rendered_prompt += (
                "\n\n【Lead 压缩上下文简报（已验证前置背景与约束）】\n" + task.context_brief
            )
        if peer_digest:
            rendered_prompt += "\n\n【同伴已发现情报与共享工件（禁止重复采集）】\n" + peer_digest
        result = react.harness.run(
            session=session,
            tools=react.tools(),
            prompt=rendered_prompt,
            system_prompt=system or "",
            max_turns=max_steps,
            before_turn=react.before_turn,
            on_unknown_tool=react.unknown_tool,
        )

        executions = react.ledger.executions
        time_references = [
            record.summary
            for record in executions
            if record.name == CLOCK_TOOL and record.succeeded
        ]
        source_records = [record for record in executions if record.name != CLOCK_TOOL]
        clock_only = bool(executions) and not source_records
        findings = react.findings
        final_summary = (findings.findings_summary if findings is not None else "") or (
            result.content or ""
        ).strip()
        key_metrics = list(findings.key_metrics) if findings is not None else []
        if clock_only:
            final_summary = "、".join(time_references) or "未读取到当前时间。"
            key_metrics = []
        elif not final_summary:
            final_summary, fallback_metrics = react.synthesize()
            if not key_metrics:
                key_metrics = fallback_metrics

        elapsed = round(time.perf_counter() - t0, 2)
        channel = "clock" if clock_only else _channel(task, executions)
        status = _evidence_status(source_records or executions)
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
            scratch_files=tuple(react.scratch_files),
        )
        extra: dict[str, Any] = {
            "model_tier": task.model_tier,
            "step_signature": signature,
            "reused_from_artifact": False,
        }
        if status != "error":
            artifact = StepArtifact(
                signature=signature,
                task_id=task.task_id,
                role=task.role,
                goal=task.goal,
                seed_queries=task.seed_queries,
                context_brief=task.context_brief,
                evidence=dict(evidence),
                transition=dict(transition),
                metadata={
                    "model_tier": task.model_tier,
                    "channel": channel,
                    "elapsed": elapsed,
                },
            )
            extra["step_artifact"] = artifact.to_dict()
        publish_board(
            task_key=task.task_id,
            role=task.role,
            evidence=evidence,
            ledger=react.ledger,
            elapsed=elapsed,
            extra=extra,
        )
        return {"evidence_pool": [evidence], "audit_trail": [transition]}
