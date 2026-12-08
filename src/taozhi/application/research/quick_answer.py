"""速答 Worker：一次问答、最多一次工具调用，循环与账本复用 Agent Harness。"""
from __future__ import annotations

import json
import time
from contextlib import ExitStack
from typing import Any, Dict, List, Mapping

from taozhi.domain import telemetry

from taozhi.application.agent.contracts import (
    AgentTool,
    AssistantMessage,
    text_turn,
    tool_call_turn,
)
from taozhi.application.agent.harness import AgentHarness
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.ai.types import Tool, ToolCall
from taozhi.domain.interfaces.model_runtime import ModelClient, ModelTier, get_model_runtime
from taozhi.domain.text_guard import sanitize, sanitize_tool_preview
from taozhi.domain.tool_result import ToolOutcome
from taozhi.domain.agent_catalog import agent_display_name
from taozhi.domain.errors import Denied
from taozhi.domain.research import (
    AgentRunState,
    ResearchStatus,
    StopReason,
    ToolCaller,
    classify_research_scope,
    enforce_tool_allowed,
    tools_for_caller,
)
from .evidence import build_evidence, build_transition, publish_board
from .hooks import get_hooks, is_cancelled
from .progress import agent_finished, agent_started
from .prompts import RESEARCH_PROMPTS
from .task_board import current_task_board
from .schemas import AutonomousAgentState, _QuickAnswerSchema

_INSUFFICIENT = "当前没有足够的授权资料，暂时无法确认这一问题的结论。"


def _tool_arguments(decision: _QuickAnswerSchema) -> Dict[str, Any]:
    """把速答决策转换为 MCP 工具参数。"""
    if decision.tool_name == "get_current_time":
        return {"timezone": decision.timezone} if decision.timezone is not None else {}
    if decision.tool_name == "fetch_web_page":
        return {"url": decision.query_or_url.strip()}
    if decision.tool_name == "search_1688":
        return {"keyword": decision.query_or_url.strip()}
    return {"query": decision.query_or_url.strip()}


def _build_quick_prompt(query: str, keyword: str, specs: List[Dict[str, Any]]) -> tuple[str, str]:
    """渲染速答 Worker 的决策提示词。"""
    system, user = RESEARCH_PROMPTS.render(
        "research.quick.decision",
        {
            "query": sanitize(query),
            "keyword": sanitize(keyword),
            "specs": json.dumps(specs, ensure_ascii=False),
        },
    )
    return system or "", user or ""


def _answer_from_observation(
    *,
    llm: ModelClient,
    query: str,
    keyword: str,
    tool_name: str,
    observation: str,
    gaps: List[str],
) -> str:
    """在工具观测后生成最终简洁回答；失败时返回空串由调用方降级。"""
    system, prompt = RESEARCH_PROMPTS.render(
        "research.quick.answer",
        {
            "query": sanitize(query),
            "keyword": sanitize(keyword),
            "tool_name": tool_name,
            "observation": observation,
        },
    )
    try:
        return llm.chat(
            prompt or "",
            tier=ModelTier.FAST,
            system=system or "",
            max_tokens=4096,
        ).strip()
    except Exception as exc:
        telemetry.record_diagnostic("workflow.summary", "fallback", exc)
        gaps.append("速答模型暂时不可用。")
        return ""


class _QuickAnswerRun:
    """一次速答运行的业务策略：首轮决策、单次工具、次轮基于真实观测成文。"""

    def __init__(
        self,
        *,
        hooks: Any,
        adapter: Any,
        specs: List[Dict[str, Any]],
        scope: Any,
        query: str,
        keyword: str,
        remaining_seconds: float,
        llm: ModelClient,
    ) -> None:
        """保存速答运行的上下文与账本容器。"""
        self.hooks = hooks
        self.adapter = adapter
        self.specs = specs
        self.scope = scope
        self.query = query
        self.keyword = keyword
        self.remaining_seconds = remaining_seconds
        self.llm = llm
        self.role = agent_display_name("research.quick_answer")
        self.harness = AgentHarness()
        self.answer = ""
        self.thought = ""
        self.channel = "direct"
        self.platform_items: Dict[str, List[Dict[str, Any]]] = {}
        self.time_references: List[str] = []
        self.observation = ""
        self.refused = False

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
            for spec in self.specs
            if spec.get("name")
        )

    def _executor(self, tool_name: str):
        """绑定工具名的执行闭包。"""

        def execute(arguments: Mapping[str, Any]) -> str:
            """执行一次速答授权工具。"""
            return self.run_tool(tool_name, dict(arguments))

        return execute

    def decide(self, turn: int, context: Any) -> AssistantMessage:
        """首轮做一次结构化决策，次轮基于真实观测成文。"""
        del context
        if turn > 1:
            return self._answer_turn()
        decision = self._decide_tool_or_answer()
        self.thought = decision.thought or "速答专员直接回答"
        if decision.action == "answer":
            self.answer = decision.answer.strip()
            for gap in decision.gaps:
                self.ledger.note_gap(str(gap))
            return text_turn(self.answer)
        tool_name = decision.tool_name.strip()
        query_or_url = decision.query_or_url.strip()
        try:
            if not query_or_url and tool_name != "get_current_time":
                raise Denied("速答工具缺少查询词或网址", "INVALID_TOOL_ARGUMENTS", 400)
            enforce_tool_allowed(tool_name, self.scope, caller=ToolCaller.QUICK_ANSWER)
        except Denied as exc:
            self._record_refusal(tool_name, exc)
            return text_turn("")
        return tool_call_turn(tool_name, _tool_arguments(decision))

    def _decide_tool_or_answer(self) -> _QuickAnswerSchema:
        """调用速答模型获取一次工具/直答决策，失败时如实降级。"""
        system, prompt = _build_quick_prompt(self.query, self.keyword, self.specs)
        try:
            raw = self.llm.chat_json(
                prompt=prompt,
                schema=_QuickAnswerSchema,
                tier=ModelTier.FAST,
                system=system,
                retries=2,
            )
            return raw if isinstance(raw, _QuickAnswerSchema) else _QuickAnswerSchema.model_validate(raw)
        except Exception as exc:
            telemetry.record_diagnostic("workflow.plan", "fallback", exc)
            return _QuickAnswerSchema(
                action="answer",
                thought="速答模型不可用",
                answer="",
                gaps=["速答模型暂时不可用。"],
            )

    def _answer_turn(self) -> AssistantMessage:
        """基于一次真实工具观测成文；工具失败或越权时不得编造结论。"""
        if self.refused or not self.observation:
            return text_turn("")
        last = self.ledger.executions[-1] if self.ledger.executions else None
        if last is not None and last.failed:
            return text_turn("")
        self.answer = _answer_from_observation(
            llm=self.llm,
            query=self.query,
            keyword=self.keyword,
            tool_name=last.name if last is not None else "",
            observation=self.observation,
            gaps=self.ledger.gaps,
        )
        return text_turn(self.answer)

    def unknown_tool(self, call: ToolCall) -> str:
        """记录越权或未注册工具调用，保证速答不越界。"""
        try:
            enforce_tool_allowed(call.name, self.scope, caller=ToolCaller.QUICK_ANSWER)
        except Denied as exc:
            self._record_refusal(call.name, exc)
            return exc.message
        exc = Denied(f"工具 {call.name} 未注册，已被拒绝执行", "UNKNOWN_TOOL", 403)
        self._record_refusal(call.name, exc)
        return exc.message

    def _record_refusal(self, tool_name: str, exc: Denied) -> None:
        """登记一次未派发的拒绝；越权调用不写入工具账本，只记缺口。"""
        self.refused = True
        self.ledger.note_gap(exc.message)
        telemetry.record_diagnostic(
            "permission.denied" if exc.status == 403 else "tool.error", "failed", exc
        )
        del tool_name

    def run_tool(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """执行一次授权工具并采集观测、渠道与缺口。"""
        try:
            outcome = self.adapter.call_tool(
                tool_name,
                arguments,
                remaining_seconds=self.remaining_seconds,
                cancel_event=self.hooks.cancel_event,
            )
            self.ledger.record_outcome(outcome, arguments)
            self._collect_channel(tool_name, outcome)
            if outcome.status in ("error", "timeout", "cancelled"):
                self.ledger.note_gap(
                    f"{tool_name}({outcome.status}): {outcome.error_reason or '无匹配数据'}"
                )
            elif outcome.status == "empty":
                self.ledger.note_gap(f"{tool_name}: 未返回匹配结果。")
            text_preview, injection_hits = sanitize_tool_preview(outcome.text_preview)
            if injection_hits:
                self.ledger.note_gap(
                    f"{tool_name} 返回内容触发外部注入警告（{','.join(injection_hits)}）"
                )
            self.observation = json.dumps(
                {
                    "tool": tool_name,
                    "status": outcome.status,
                    "data_count": outcome.data_count,
                    "preview": text_preview,
                },
                ensure_ascii=False,
            )
            return self.observation
        except Exception as exc:
            self.ledger.note_gap(f"{tool_name or '速答工具'} 调用失败：{type(exc).__name__}")
            telemetry.record_diagnostic("tool.error", "failed", exc)
            return ""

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
            self.channel = "web"
            self.platform_items = {
                "web": [item for item in outcome.items if isinstance(item, dict)][:10]
            }

    def evidence_status(self) -> str:
        """按真实回执判定速答证据状态。"""
        if self.refused:
            return "error"
        if not self.ledger.executions:
            return "ok" if self.answer else "empty"
        last = self.ledger.executions[-1]
        if last.failed:
            return "error"
        if last.status == "ok" and last.data_count > 0 and self.answer:
            return "ok"
        return "empty"


def quick_answer_worker_node(state: AutonomousAgentState) -> Dict[str, Any]:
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

    with ExitStack() as resources:
        llm = resources.enter_context(
            get_model_runtime().client(on_attempt=hooks.model_call_observer("research.quick_answer"))
        )
        run = _QuickAnswerRun(
            hooks=hooks,
            adapter=adapter,
            specs=specs,
            scope=scope,
            query=query,
            keyword=keyword,
            remaining_seconds=remaining,
            llm=llm,
        )
        agent_started(hooks, role)
        run.harness.run(
            tools=run.tools(),
            responder=run.decide,
            prompt=query,
            max_turns=2,
            on_unknown_tool=run.unknown_tool,
        )

    answer = run.answer
    if not answer:
        answer = _INSUFFICIENT + (f"\n\n缺口：{'；'.join(run.ledger.gaps)}" if run.ledger.gaps else "")
    status = run.evidence_status()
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
        decision_reason=run.thought or "速答专员直接回答",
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
        "decision_reason": run.thought or "速答专员直接回答",
        "system_status": ResearchStatus.COMPLETED.value,
        "stop_reason": StopReason.COMPLETED.value,
        "cancelled": False,
    }