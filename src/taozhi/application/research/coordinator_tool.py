"""协调员直接工具节点：执行一次轻量核验，证据回写黑板后回到协调员。"""

from __future__ import annotations

import time
from typing import Any

from taozhi.application.agent.harness import ToolExecution, ToolLedger
from taozhi.domain import telemetry
from taozhi.domain.errors import Denied
from taozhi.domain.interfaces.mcp import get_mcp_client
from taozhi.domain.research import (
    SOURCING_TOOLS,
    AgentRunState,
    ResearchStatus,
    StopReason,
    ToolCaller,
    classify_research_scope,
    enforce_tool_allowed,
)
from taozhi.domain.tool_result import ToolOutcome

from .evidence import build_evidence, build_transition, publish_board
from .hooks import emit_progress, get_hooks, is_cancelled
from .schemas import AutonomousAgentState
from .task_board import current_task_board


def _tool_spec(adapter: Any, tool_name: str) -> dict[str, Any]:
    """按工具名查询已注册 MCP 工具的 Schema 定义。"""
    list_fn = getattr(adapter, "list_tool_specs", None)
    if list_fn is None:
        return {}
    for spec in list_fn([tool_name]):
        if str(spec.get("name") or "") == tool_name:
            return dict(spec)
    return {}


def _arguments(state: AutonomousAgentState, spec: dict[str, Any]) -> dict[str, Any]:
    """优先采用结构化 tool_args，否则按目标工具 Schema 映射单参并校验必填项。"""
    explicit = state.get("tool_args")
    if isinstance(explicit, dict) and explicit:
        return dict(explicit)

    tool_name = str(state.get("tool_name") or "").strip()
    query_or_url = str(state.get("query_or_url") or "").strip()
    timezone = state.get("timezone")
    schema = dict(spec.get("inputSchema") or {})
    props = dict(schema.get("properties") or {})
    required = [str(item) for item in (schema.get("required") or [])]

    if tool_name == "get_current_time":
        return {"timezone": timezone} if isinstance(timezone, str) and timezone.strip() else {}
    if props:
        for candidate in ("url", "keyword", "query"):
            if candidate in props:
                return {candidate: query_or_url} if query_or_url else {}
        if len(required) == 1:
            return {required[0]: query_or_url} if query_or_url else {}
        return {}
    if tool_name == "fetch_web_page":
        return {"url": query_or_url} if query_or_url else {}
    if tool_name == "search_1688":
        return {"keyword": query_or_url} if query_or_url else {}
    return {"query": query_or_url} if query_or_url else {}


def _record_failure(
    ledger: ToolLedger, tool_name: str, arguments: dict[str, Any], message: str
) -> None:
    """把一次未派发的失败登记为工具账本记录与缺口。"""
    ledger.record(
        ToolExecution(
            name=tool_name or "unknown",
            parameters=arguments,
            status="error",
            summary=message,
            dispatched=False,
        )
    )
    ledger.note_gap(message)


def coordinator_tool_node(state: AutonomousAgentState) -> dict[str, Any]:
    """执行协调员的一次轻量工具调用，并写入证据与审计。"""
    hooks = get_hooks(state.get("hook_run_id", ""))
    query = str(state.get("user_query") or state.get("keyword") or "")
    tool_name = str(state.get("tool_name") or "").strip()
    current_calls = int(state.get("coordinator_tool_calls", 0))
    started = time.perf_counter()

    if is_cancelled(hooks, bool(state.get("cancelled", False))):
        return {
            "cancelled": True,
            "system_status": ResearchStatus.CANCELLED.value,
            "stop_reason": StopReason.CANCELLED.value,
        }

    scope = classify_research_scope(query, list(state.get("steering_inbox") or []))
    board = current_task_board()
    task_key = f"coordinator_{current_calls + 1}"
    if board is not None:
        board.create_adhoc(
            task_key=task_key,
            role="research.orchestrator",
            brief={
                "goal": f"协调员轻量核验：{tool_name}",
                "channel_hint": "web",
                "output_format": "evidence",
            },
            owner_agent="research.orchestrator",
        )
    adapter = get_mcp_client()
    spec = _tool_spec(adapter, tool_name)
    arguments = _arguments(state, spec)
    ledger = ToolLedger()
    outcome: ToolOutcome | None = None
    try:
        enforce_tool_allowed(tool_name, scope, caller=ToolCaller.ORCHESTRATOR)
        required = list((spec.get("inputSchema") or {}).get("required") or [])
        if not required and tool_name != "get_current_time" and not spec:
            if tool_name in ("fetch_web_page", "fetch_1688_offer_detail"):
                required = ["url"]
            elif tool_name == "search_1688":
                required = ["keyword"]
            elif tool_name == "fetch_amazon_listing":
                required = ["asin_or_url"]
            else:
                required = ["query"]
        missing = [
            key
            for key in required
            if key not in arguments
            or arguments[key] is None
            or (isinstance(arguments[key], str) and not arguments[key].strip())
        ]
        if missing:
            raise Denied(
                f"协调员工具缺少必填参数：{', '.join(missing)}", "INVALID_TOOL_ARGUMENTS", 400
            )
        emit_progress(hooks, f"[tool_execution_start] [调研协调员] 直接调用工具 {tool_name}")
        total_timeout = float(state.get("timeout_seconds") or 450.0)
        started_at = float(state.get("started_at") or 0.0)
        rem_budget = (
            max(1.0, total_timeout - max(0.0, time.time() - started_at))
            if started_at > 0
            else max(1.0, total_timeout)
        )
        outcome = adapter.call_tool(
            tool_name,
            arguments,
            remaining_seconds=rem_budget,
            cancel_event=hooks.cancel_event,
        )
        summary = (
            f"{tool_name} 返回 {outcome.data_count} 条结果"
            if outcome.status == "ok"
            else f"{tool_name} 状态={outcome.status}: {outcome.error_reason or '无匹配数据'}"
        )
        execution = ledger.record_outcome(outcome, arguments, summary=summary)
        if outcome.status in ("error", "timeout", "cancelled"):
            ledger.note_gap(
                f"{tool_name}({outcome.status}): {outcome.error_reason or '无匹配数据'}"
            )
        elif outcome.status == "empty":
            ledger.note_gap(f"{tool_name}: 未返回匹配结果。")
        emit_progress(
            hooks,
            f"[tool_execution_end] [调研协调员] {tool_name or '工具'} 核验完成 · {execution.summary}",
        )
    except Denied as exc:
        _record_failure(ledger, tool_name, arguments, exc.message)
        telemetry.record_diagnostic(
            "permission.denied" if exc.status == 403 else "tool.error", "failed", exc
        )
    except Exception as exc:
        _record_failure(
            ledger,
            tool_name,
            arguments,
            f"{tool_name or '协调工具'} 调用失败：{type(exc).__name__}",
        )
        telemetry.record_diagnostic("tool.error", "failed", exc)

    elapsed = round(time.perf_counter() - started, 2)
    channel = (
        "clock"
        if tool_name == "get_current_time"
        else ("sourcing" if tool_name in SOURCING_TOOLS else "web")
    )
    platform_items: dict[str, list[dict[str, Any]]] = {}
    time_references: list[str] = []
    status = "error"
    if outcome is not None:
        status = outcome.status
        if tool_name == "get_current_time" and outcome.items:
            reading = str(outcome.items[0].get("current_time") or "")
            if reading:
                time_references.append(f"{reading} ({outcome.items[0].get('timezone', '')})")
        elif outcome.items:
            platform_items = {
                channel: [item for item in outcome.items if isinstance(item, dict)][:10]
            }

    evidence = build_evidence(
        evidence_id=f"coord_{state.get('job_id') or 'task'}_{current_calls + 1}",
        agent_id="research.orchestrator",
        role="research.orchestrator",
        channel=channel,
        goal=f"协调员轻量核验：{tool_name}",
        status=status,
        summary=ledger.executions[-1].summary if ledger.executions else "协调员工具未返回结果",
        ledger=ledger,
        elapsed=elapsed,
        platform_items=platform_items,
        time_references=time_references,
    )
    transition = build_transition(
        agent_id="research.orchestrator",
        role="research.orchestrator",
        task_id=task_key,
        agent_type="coordinator",
        state_from=AgentRunState.COORDINATING.value,
        state_to=(
            AgentRunState.COMPLETED.value
            if status != "error"
            else AgentRunState.PARTIAL_OR_FAILED.value
        ),
        decision_reason=str(state.get("decision_reason") or "协调员轻量核验"),
        ledger=ledger,
        elapsed=elapsed,
    )
    publish_board(
        task_key=task_key,
        role="research.orchestrator",
        evidence=evidence,
        ledger=ledger,
        elapsed=elapsed,
    )
    return {
        "evidence_pool": [evidence],
        "audit_trail": [transition],
        "coordinator_tool_calls": current_calls + 1,
        "system_status": ResearchStatus.RUNNING.value,
        "stop_reason": StopReason.CONTINUE.value,
        "cancelled": False,
    }
