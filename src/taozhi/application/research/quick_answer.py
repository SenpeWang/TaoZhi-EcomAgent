"""速答 Worker：原生工具调用，最多一次工具调用，Harness 负责账本与循环。"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from contextlib import ExitStack
from typing import Any

from taozhi.domain import telemetry
from taozhi.domain.agent.contracts import AgentStop, AgentTool
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.ai.types import Tool, ToolCall
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.agent_runtime import get_agent_runtime
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.interfaces.model_runtime import get_model_runtime
from taozhi.domain.research import (
    SOURCING_TOOLS,
    AgentRunState,
    ResearchStatus,
    StopReason,
    ToolCaller,
    classify_research_scope,
    enforce_tool_allowed,
    tools_for_caller,
)
from taozhi.domain.text_guard import sanitize_tool_preview
from taozhi.domain.tool_result import ToolOutcome

from .evidence import build_evidence, build_transition, publish_board
from .hooks import get_hooks, is_cancelled
from .progress import agent_finished, agent_started
from .prompts import RESEARCH_PROMPTS
from .schemas import AutonomousAgentState
from .task_board import current_task_board

_INSUFFICIENT = "当前没有足够的授权资料，暂时无法确认这一问题的结论。"


class _QuickAnswerRun:
    """一次速答运行的业务策略：单次工具调用、观测回填与越权拒绝。"""

    def __init__(
        self,
        *,
        hooks: Any,
        adapter: Any,
        scope: Any,
        query: str,
        keyword: str,
        remaining_seconds: float,
    ) -> None:
        """保存速答运行的上下文与账本容器。"""
        self.hooks = hooks
        self.adapter = adapter
        self.scope = scope
        self.query = query
        self.keyword = keyword
        self.remaining_seconds = remaining_seconds
        self.role = agent_display_name("research.quick_answer")
        self.harness = get_agent_runtime().create_harness()
        self.channel = "direct"
        self.platform_items: dict[str, list[dict[str, Any]]] = {}
        self.time_references: list[str] = []
        self.refused = False

    @property
    def ledger(self):
        """返回本次运行的工具账本。"""
        return self.harness.ledger

    def tools(self, specs: list[dict[str, Any]]) -> tuple[AgentTool, ...]:
        """把本次允许的 MCP 工具适配为 Agent 工具目录。"""
        return tuple(
            AgentTool(
                spec=Tool(
                    name=str(spec["name"]),
                    description=str(spec.get("description") or ""),
                    parameters=dict(spec.get("inputSchema") or {}),
                    output_schema=spec.get("outputSchema"),
                ),
                execute=self._executor(str(spec["name"])),
            )
            for spec in specs
            if spec.get("name")
        )

    def _executor(self, tool_name: str):
        """绑定工具名的执行闭包。"""

        def execute(arguments: Mapping[str, Any]) -> str:
            """执行一次速答授权工具并返回观测。"""
            return self.run_tool(tool_name, dict(arguments))

        return execute

    def unknown_tool(self, call: ToolCall) -> str:
        """记录越权或未注册工具调用，保证速答不越界。"""
        try:
            enforce_tool_allowed(call.name, self.scope, caller=ToolCaller.QUICK_ANSWER)
        except Denied as exc:
            return self._record_refusal(exc)
        return self._record_refusal(
            Denied(f"工具 {call.name} 未注册，已被拒绝执行", "UNKNOWN_TOOL", 403)
        )

    def _record_refusal(self, exc: Denied) -> str:
        """登记一次未派发的拒绝；越权调用不写入工具账本，只记缺口。"""
        self.refused = True
        self.ledger.note_gap(exc.message)
        telemetry.record_diagnostic(
            "permission.denied" if exc.status == 403 else "tool.error", "failed", exc
        )
        return exc.message

    def before_turn(self, turn: int, agent: Any) -> AgentStop | None:
        """每轮开始前响应任务取消信号。"""
        del turn, agent
        if is_cancelled(self.hooks):
            self.ledger.note_gap("任务中途取消")
            return AgentStop.CANCELLED
        return None

    def run_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        """执行一次授权工具并采集观测、渠道与缺口，强制单次工具上限。"""
        if self.ledger.executions:
            return "速答仅允许调用一次工具，请直接根据已有工具结果作答。"
        try:
            enforce_tool_allowed(tool_name, self.scope, caller=ToolCaller.QUICK_ANSWER)
        except Denied as exc:
            return self._record_refusal(exc)
        try:
            outcome = self.adapter.call_tool(
                tool_name,
                arguments,
                remaining_seconds=self.remaining_seconds,
                cancel_event=self.hooks.cancel_event,
            )
            self.ledger.record_outcome(outcome, arguments)
            self._collect_channel(tool_name, outcome)
            if outcome.status in ("error", "timeout", "unknown", "cancelled"):
                self.ledger.note_gap(
                    f"{tool_name}({outcome.status}): {outcome.error_reason or '无匹配数据'}"
                )
            elif outcome.status == "empty":
                self.ledger.note_gap(f"{tool_name}: 未返回匹配结果。")
            return self._observation(tool_name, outcome)
        except Exception as exc:
            self.ledger.note_gap(f"{tool_name or '速答工具'} 调用失败：{type(exc).__name__}")
            telemetry.record_diagnostic("tool.error", "failed", exc)
            return json.dumps(
                {"tool": tool_name, "status": "error", "preview": ""}, ensure_ascii=False
            )

    def _observation(self, tool_name: str, outcome: ToolOutcome) -> str:
        """净化外部预览并返回给模型的原生工具结果。"""
        text_preview, injection_hits = sanitize_tool_preview(outcome.text_preview)
        if injection_hits:
            self.ledger.note_gap(
                f"{tool_name} 返回内容触发外部注入警告（{','.join(injection_hits)}）"
            )
        return json.dumps(
            {
                "tool": tool_name,
                "status": outcome.status,
                "data_count": outcome.data_count,
                "preview": text_preview,
            },
            ensure_ascii=False,
        )

    def _collect_channel(self, tool_name: str, outcome: ToolOutcome) -> None:
        """按工具回执归集渠道、时间参照与平台条目。"""
        if tool_name == "get_current_time":
            self.channel = "clock"
            if outcome.items:
                reading = str(outcome.items[0].get("current_time") or "")
                if reading:
                    self.time_references.append(
                        f"{reading} ({outcome.items[0].get('timezone', '')})"
                    )
        elif outcome.items:
            channel = "sourcing" if tool_name in SOURCING_TOOLS else "web"
            self.channel = channel
            self.platform_items = {
                channel: [item for item in outcome.items if isinstance(item, dict)][:10]
            }

    def evidence_status(self, answer: str) -> str:
        """按真实回执判定速答证据状态。"""
        if self.refused:
            return "error"
        if not self.ledger.executions:
            return "ok" if answer else "empty"
        last = self.ledger.executions[-1]
        if last.failed:
            return "error"
        if last.status == "ok" and last.data_count > 0 and answer:
            return "ok"
        return "empty"


def quick_answer_worker_node(state: AutonomousAgentState) -> dict[str, Any]:
    """速答 Worker：一次问答，最多一次工具调用，直接给出简洁回答并回写证据。"""
    hooks = get_hooks(state.get("hook_run_id", ""))
    query = str(state.get("user_query") or state.get("keyword") or "")
    keyword = str(state.get("keyword") or "")
    steering = list(state.get("steering_inbox") or [])
    started_at = float(state.get("started_at") or time.time())
    timeout_seconds = float(state.get("timeout_seconds") or 450.0)
    remaining = max(1.0, timeout_seconds - max(0.0, time.time() - started_at))

    if is_cancelled(hooks, bool(state.get("cancelled", False))):
        return {
            "cancelled": True,
            "report": "",
            "system_status": ResearchStatus.CANCELLED.value,
            "stop_reason": StopReason.CANCELLED.value,
        }

    scope = classify_research_scope(query, steering)
    board = current_task_board()
    if board is not None:
        board.create_adhoc(
            task_key="quick_answer",
            role="research.quick_answer",
            brief={"goal": query, "channel_hint": "direct", "output_format": "text"},
            owner_agent="research.quick_answer",
        )
    adapter = get_mcp_client()
    specs = adapter.list_tool_specs(tools_for_caller(ToolCaller.QUICK_ANSWER, scope))
    role = agent_display_name("research.quick_answer")
    tool_started = time.perf_counter()
    run = _QuickAnswerRun(
        hooks=hooks,
        adapter=adapter,
        scope=scope,
        query=query,
        keyword=keyword,
        remaining_seconds=remaining,
    )
    with ExitStack() as resources:
        session = resources.enter_context(
            get_model_runtime().agent_client(
                on_attempt=hooks.model_call_observer("research.quick_answer")
            )
        )
        agent_started(hooks, role)
        system, prompt = RESEARCH_PROMPTS.render(
            "research.quick.decision", {"query": query, "keyword": keyword}
        )
        result = run.harness.run(
            session=session,
            tools=run.tools(specs),
            prompt=prompt or "",
            system_prompt=system or "",
            max_turns=2,
            before_turn=run.before_turn,
            on_unknown_tool=run.unknown_tool,
        )

    answer = (result.content or "").strip()
    if not answer:
        answer = _INSUFFICIENT + (
            f"\n\n缺口：{'；'.join(run.ledger.gaps)}" if run.ledger.gaps else ""
        )
    status = run.evidence_status(answer)
    elapsed = round(time.perf_counter() - tool_started, 2)
    agent_finished(hooks, role, status, elapsed, stage="完成一次问答")

    evidence = build_evidence(
        evidence_id=f"quick_{state.get('job_id') or 'task'}",
        agent_id="research.quick_answer",
        role="research.quick_answer",
        channel=run.channel,
        goal=query,
        status=status,
        summary=answer,
        ledger=run.ledger,
        elapsed=elapsed,
        platform_items=run.platform_items,
        time_references=run.time_references,
    )
    transition = build_transition(
        agent_id="research.quick_answer",
        role="research.quick_answer",
        task_id="quick_answer",
        agent_type="quick_answer",
        state_from=AgentRunState.ANSWERING.value,
        state_to=(
            AgentRunState.COMPLETED.value
            if status != "error"
            else AgentRunState.PARTIAL_OR_FAILED.value
        ),
        decision_reason="速答专员直接回答",
        ledger=run.ledger,
        elapsed=elapsed,
    )
    publish_board(
        task_key="quick_answer",
        role="research.quick_answer",
        evidence=evidence,
        ledger=run.ledger,
        elapsed=elapsed,
    )
    return {
        "report": answer,
        "outline": [],
        "evidence_pool": [evidence],
        "audit_trail": [transition],
        "decision_reason": "速答专员直接回答",
        "system_status": ResearchStatus.COMPLETED.value,
        "stop_reason": StopReason.COMPLETED.value,
        "cancelled": False,
    }
