"""采集调研执行结果，并将合成记录还原为可独立评分的观测。"""

from __future__ import annotations

import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from taozhi.domain.research import SOURCE_TOOLS
from taozhi.infrastructure.ai.deadline import model_run_budget

from .contracts import validate_dialogue, validate_state


def _unknown_usage() -> dict:
    """返回未计量调用的 Token 使用占位值。

    Returns:
        调用次数与 Token 全为空的统计字典。
    """
    return {
        "model_calls": None,
        "measured_calls": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
    }


@dataclass
class AgentRunResult:
    """一次真实运行或记录重评分的观测。缺失的计量和证据保持未知。"""

    report: str
    system_status: str
    tool_calls: list[dict] = field(default_factory=list)
    subagents_count: int | None = None
    elapsed: float | None = None
    trace_id: str = ""
    steering_applied: bool = False
    error: str | None = None
    evidence_ids: list[str] | None = None
    token_usage: dict = field(default_factory=_unknown_usage)
    stop_reason: str | None = None
    tool_trace_complete: bool = True
    model_names: list[str] = field(default_factory=list)
    steering_after_sequence: int | None = None
    subagent_roles: list[str] = field(default_factory=list)
    evidence_roles: list[str] = field(default_factory=list)
    route_decision: str | None = None
    mission_id: str | None = None
    run_phases: list[str] | None = None
    delivery_status: str | None = None
    acceptance_outcome: str | None = None
    operation_count: int | None = None
    dialogue: list[dict] | None = None
    final_state: dict | None = None


_EVAL_PRINCIPAL_LOCK = threading.Lock()
_EVAL_PRINCIPAL: Any = None


def _load_eval_principal() -> Any:
    """装配工作区运行时并按配置账号加载执行主体权限，供工具 RBAC 校验使用。"""
    global _EVAL_PRINCIPAL
    with _EVAL_PRINCIPAL_LOCK:
        if _EVAL_PRINCIPAL is not None:
            return _EVAL_PRINCIPAL
        from taozhi.config import load_config
        from taozhi.domain.interfaces.ports import get_research_store
        from taozhi.interface.container import bootstrap_runtime

        bootstrap_runtime(worker=True)
        store = get_research_store()
        username = os.environ.get("ECOM_EVAL_HOST_USERNAME") or "owner"
        with store.connection() as conn:
            user_id = store.research_host.active_user_id(conn, load_config().tenant_code, username)
            if user_id is None:
                raise RuntimeError(f"数据库中不存在可用的评测账号：{username}")
            _EVAL_PRINCIPAL = store.access.load_principal(conn, user_id)
        return _EVAL_PRINCIPAL


def _run_research(*, observe_trace: Callable[[str], None], **kwargs: Any) -> dict:
    """按需加载在线依赖，绑定正式账号主体并关联独立的评测轨迹。"""
    from taozhi.application.research import graph
    from taozhi.infrastructure.observability.tracing import current_trace_id, node_span

    principal = _load_eval_principal()
    kwargs["principal"] = principal
    kwargs["tenant_id"] = principal.tenant_id
    with node_span("eval.agent_run", "CHAIN"):
        observe_trace(current_trace_id())
        return graph.execute_autonomous_agents(**kwargs)


class _RunObservation:
    """收集并行节点的用量，在首个调研来源工具完成后交付干预。"""

    def __init__(self, steering: list[str]) -> None:
        """初始化单次运行的观测状态与线程锁。

        Args:
            steering: 触发阶段预置的干预指令列表。
        """
        self._lock = threading.Lock()
        self.steering = steering
        self.tool_finished = False
        self.delivered = False
        self.received = False
        self.trace_id = ""
        self.model_attempts = 0
        self.model_names: set[str] = set()
        self.measured = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def observe_trace(self, trace_id: str) -> None:
        """记录本次运行的服务端轨迹编号。

        Args:
            trace_id: 轨迹编号。
        """
        self.trace_id = trace_id

    def observe_progress(self, stage: str, progress: int) -> None:
        """根据进度事件更新工具完成与干预接收状态。

        Args:
            stage: 进度事件文本。
            progress: 进度百分比。
        """
        with self._lock:
            completion = re.match(r"^\[tool_execution_end\] \[[^\]]+\] (\w+)\b", stage)
            if completion and completion[1] in SOURCE_TOOLS:
                self.tool_finished = True
            if stage.startswith("[steering]") and self.delivered:
                self.received = True

    def fetch_steering(self) -> list[str]:
        """在首个工具执行完成后一次性下发干预指令。

        Returns:
            干预指令列表；已下发或无指令时为空列表。
        """
        with self._lock:
            if self.tool_finished and self.steering and not self.delivered:
                self.delivered = True
                return list(self.steering)
            return []

    def observe_model(self, role: str, event: dict) -> None:
        """上游把缺失的 Token 计为零，仅在两个计数均可确认为实测时纳入小计。"""
        with self._lock:
            self.model_attempts += 1
            if isinstance(event.get("model"), str) and event["model"].strip():
                self.model_names.add(event["model"].strip())
            prompt, completion = event.get("prompt_tokens"), event.get("completion_tokens")
            if type(prompt) is int and type(completion) is int and prompt > 0 and completion > 0:
                self.measured += 1
                self.prompt_tokens += prompt
                self.completion_tokens += completion

    def usage(self, reported_calls: int | None = None) -> dict:
        """汇总模型调用次数与 Token 计量。

        Args:
            reported_calls: 服务端上报的模型调用次数。

        Returns:
            含调用次数与 Token 小计的统计字典。
        """
        with self._lock:
            count = self.model_attempts or None
            if type(reported_calls) is int and reported_calls >= 0:
                count = max(reported_calls, self.model_attempts)
            return {
                "model_calls": count,
                "measured_calls": self.measured,
                "prompt_tokens": self.prompt_tokens if self.measured else None,
                "completion_tokens": self.completion_tokens if self.measured else None,
            }


def _tool_observations(subagents: list[dict]) -> list[dict]:
    """将已送入 MCP 客户端的工具记录与派发前的授权拒绝分开。"""
    calls = []
    workers = [
        agent
        for agent in subagents
        if isinstance(agent, dict) and isinstance(agent.get("tools"), list) and agent["tools"]
    ]
    for worker in workers:
        for position, tool in enumerate(worker["tools"], start=1):
            calls.append(
                {
                    "tool_name": tool["name"],
                    "parameters": tool.get("parameters"),
                    "status": tool.get("status"),
                    "data_count": tool.get("data_count"),
                    "dispatched": tool.get("dispatched"),
                    "sequence": position if len(workers) == 1 else None,
                }
            )
    return calls


def _evidence_ids(evidence_pool: list[dict] | None) -> list[str] | None:
    """只取实际返回的有效证据与来源。空清单表示已观测但没有来源。"""
    if evidence_pool is None:
        return None
    ids = []
    for evidence in evidence_pool:
        if evidence.get("status") != "ok":
            continue
        ids.append(evidence.get("evidence_id"))
        for items in evidence.get("platform_items", {}).values():
            for item in items:
                ids.extend((item.get("evidence_id"), item.get("url")))
                if item.get("source") == "local-document":
                    ids.append(item.get("doc_id"))
    return list(dict.fromkeys(value for value in ids if isinstance(value, str) and value))


_CASE_BUDGET_ENV = "ECOM_EVAL_CASE_TIMEOUT_SECONDS"
_CASE_BUDGET_DEFAULT_SECONDS = 420.0
_CASE_BUDGET_MARGIN_SECONDS = 5.0


def _case_budget_seconds() -> float:
    """读取单例评测的墙钟预算秒数。

    Returns:
        预算秒数；缺失、非法或非正时使用默认值。
    """
    raw = os.environ.get(_CASE_BUDGET_ENV, "")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return _CASE_BUDGET_DEFAULT_SECONDS
    return value if value > 0 else _CASE_BUDGET_DEFAULT_SECONDS


class AgentEvalHarness:
    """从真实调研入口执行评测，测试可注入相同调用契约的执行函数。"""

    def __init__(self, *, execute: Callable[..., dict] = _run_research) -> None:
        """初始化评测挂架并注入被测执行函数。

        Args:
            execute: 执行单条用例并返回结果的可调用对象。
        """
        self.execute = execute

    def run(self, case: dict) -> AgentRunResult:
        """对单条用例执行一次调研并返回结构化结果。

        Args:
            case: 单条用例定义。

        Returns:
            含研报、工具轨迹与用量的运行结果。
        """
        if case.get("execution_mode") == "synthetic_trace_regrade":
            raise ValueError("此用例需要合成执行记录，请使用回放入口")
        prompt = case["prompt"]
        keyword = case.get("keyword") or prompt
        observer = _RunObservation(case.get("steering", []))
        budget = _case_budget_seconds()
        started = time.perf_counter()
        result = AgentRunResult(report="", system_status="UNKNOWN")
        outcome: dict = {}

        def execute_scoped() -> None:
            """在单例模型预算内执行被测入口并保存结果或异常。"""
            with model_run_budget(max(1.0, budget - _CASE_BUDGET_MARGIN_SECONDS)):
                try:
                    outcome["raw"] = self.execute(
                        keyword=keyword,
                        user_query=prompt,
                        job_id=f"eval_{uuid4().hex}",
                        tenant_id="eval_tenant",
                        memory_recall=False,
                        observe_trace=observer.observe_trace,
                        model_call_fn=observer.observe_model,
                        emit_event_fn=observer.observe_progress,
                        fetch_steering_fn=observer.fetch_steering,
                    )
                except Exception as exc:
                    outcome["error"] = exc

        worker = threading.Thread(target=execute_scoped, name="agent-eval-case", daemon=True)
        worker.start()
        worker.join(budget)
        timed_out = worker.is_alive()
        raw = outcome.get("raw")
        error = outcome.get("error")
        if timed_out:
            result.system_status = "TIMEOUT"
            result.error = "EvaluationTimeout"
            result.tool_trace_complete = False
        elif isinstance(error, Exception):
            result.error = type(error).__name__
            result.system_status = "FAILED"
            result.tool_trace_complete = False
        elif isinstance(raw, dict):
            result.report = raw.get("report", "")
            subagents = raw.get("subagents")
            result.tool_trace_complete = isinstance(subagents, list) and all(
                isinstance(agent, dict) and isinstance(agent.get("tools"), list)
                for agent in subagents
            )
            if isinstance(subagents, list):
                result.subagents_count = len(subagents)
                result.tool_calls = _tool_observations(subagents)
                result.subagent_roles = sorted(
                    {
                        str(agent.get("role"))
                        for agent in subagents
                        if isinstance(agent, dict) and agent.get("role")
                    }
                )
            evidence_pool = raw.get("evidence_pool")
            result.evidence_ids = _evidence_ids(evidence_pool)
            if isinstance(evidence_pool, list):
                result.evidence_roles = sorted(
                    {
                        str(item.get("role"))
                        for item in evidence_pool
                        if isinstance(item, dict) and item.get("role")
                    }
                )
            result.system_status = raw.get("system_status") or "UNKNOWN"
            result.stop_reason = raw.get("stop_reason")
        result.token_usage = observer.usage(
            raw.get("model_calls") if isinstance(raw, dict) else None
        )
        result.trace_id = observer.trace_id
        result.elapsed = time.perf_counter() - started
        result.steering_applied = observer.received
        result.model_names = sorted(observer.model_names)
        return result


def _nonnegative_integer(value: Any) -> bool:
    """判断取值是否为非负整数。

    Args:
        value: 待判断的取值。

    Returns:
        是否非负整数。
    """
    return type(value) is int and value >= 0


def _transcript_usage(raw: dict | None) -> dict:
    """解析回放记录中的 Token 使用并校验计量口径。

    Args:
        raw: 回放记录中的 token_usage 段。

    Returns:
        规整后的 Token 使用统计。
    """
    if raw is None:
        return _unknown_usage()
    if not isinstance(raw, dict):
        raise ValueError("token_usage 必须是对象")
    if raw.keys() - _unknown_usage().keys():
        raise ValueError("token_usage 包含未知计量字段")
    usage = {**_unknown_usage(), **raw}
    calls, measured = usage["model_calls"], usage["measured_calls"]
    if calls is not None and not _nonnegative_integer(calls):
        raise ValueError("model_calls 必须是非负整数")
    if not _nonnegative_integer(measured) or (calls is not None and measured > calls):
        raise ValueError("measured_calls 超出可用调用数")
    for key in ("prompt_tokens", "completion_tokens"):
        value = usage[key]
        if measured and not _nonnegative_integer(value):
            raise ValueError("有计量的调用必须提供输入和输出 Token 数")
        if not measured and value is not None:
            raise ValueError("没有计量的调用不能提供 Token 小计")
    return usage


def replay_transcript(case: dict, transcript: dict) -> AgentRunResult:
    """校验并重评分合成执行记录，整个入口独立于模型、工具、数据库和追踪 SDK。"""
    if not isinstance(transcript, dict) or transcript.get("case_id") != case["id"]:
        raise ValueError("记录中的 case_id 必须匹配待评分用例")
    if "fixture_version" in case and (
        type(transcript.get("fixture_version")) is not int
        or transcript["fixture_version"] != case["fixture_version"]
    ):
        raise ValueError("记录与用例的合成证据版本不匹配")
    status = transcript.get("system_status")
    report = transcript.get("report")
    if not isinstance(status, str) or not status.strip() or not isinstance(report, str):
        raise ValueError("合成记录必须提供 system_status 与 report")
    calls = transcript.get("tool_calls")
    if not isinstance(calls, list):
        raise ValueError("tool_calls 必须是数组")
    sequences = set()
    for call in calls:
        if (
            not isinstance(call, dict)
            or not isinstance(call.get("tool_name"), str)
            or not call["tool_name"].strip()
        ):
            raise ValueError("调用记录必须提供工具名")
        if call.get("parameters") is not None and not isinstance(call["parameters"], dict):
            raise ValueError("parameters 必须是对象")
        if call.get("status") is not None and call["status"] not in (
            "ok",
            "empty",
            "error",
            "timeout",
            "cancelled",
        ):
            raise ValueError("调用记录包含未知工具状态")
        if call.get("dispatched") is not None and type(call["dispatched"]) is not bool:
            raise ValueError("dispatched 必须是布尔值")
        if call.get("data_count") is not None and not _nonnegative_integer(call["data_count"]):
            raise ValueError("data_count 必须是非负整数")
        if "started_ms" in call or "finished_ms" in call:
            start, finish = call.get("started_ms"), call.get("finished_ms")
            if (
                not _nonnegative_integer(start)
                or not _nonnegative_integer(finish)
                or start >= finish
            ):
                raise ValueError("并行观测须提供有效的工具起止时间")
        sequence = call.get("sequence")
        if sequence is not None:
            if not _nonnegative_integer(sequence) or sequence in sequences:
                raise ValueError("sequence 必须是唯一的非负整数")
            sequences.add(sequence)
    ids = transcript.get("evidence_ids")
    if ids is not None and (
        not isinstance(ids, list) or not all(isinstance(i, str) and i.strip() for i in ids)
    ):
        raise ValueError("evidence_ids 必须是证据标识数组")
    elapsed = transcript.get("elapsed")
    if elapsed is not None and (
        type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0
    ):
        raise ValueError("elapsed 必须是有限的非负数")
    steering = transcript.get("steering_applied", False)
    complete = transcript.get("tool_trace_complete", True)
    if type(steering) is not bool or type(complete) is not bool:
        raise ValueError("steering_applied 与 tool_trace_complete 必须是布尔值")
    boundary = transcript.get("steering_after_sequence")
    if boundary is not None and (
        not steering
        or not _nonnegative_integer(boundary)
        or (boundary != 0 and boundary not in sequences)
    ):
        raise ValueError("干预边界须关联到指令到达前的最后一次调用序号，启动前指令使用 0")
    trace_id = transcript.get("trace_id", "")
    subagent_roles = transcript.get("subagent_roles", [])
    evidence_roles = transcript.get("evidence_roles", [])
    for label, values in (("subagent_roles", subagent_roles), ("evidence_roles", evidence_roles)):
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError(f"{label} 必须是字符串数组")
    model_names = transcript.get("model_names", [])
    if not isinstance(model_names, list) or not all(
        isinstance(name, str) and name.strip() for name in model_names
    ):
        raise ValueError("model_names 必须是已观察到的模型名称列表")
    error, stop_reason = transcript.get("error"), transcript.get("stop_reason")
    if not isinstance(trace_id, str) or any(
        value is not None and not isinstance(value, str) for value in (error, stop_reason)
    ):
        raise ValueError("trace_id、stop_reason 和 error 必须是字符串")
    dialogue, final_state = transcript.get("dialogue"), transcript.get("final_state")
    if dialogue is not None:
        validate_dialogue(dialogue)
        if dialogue[-1]["calls_so_far"] > sum(call.get("dispatched") is True for call in calls):
            raise ValueError("对话记录的工具次数超出已观测调用")
    if final_state is not None:
        validate_state(final_state)
    return AgentRunResult(
        report=report,
        tool_calls=calls,
        elapsed=elapsed,
        trace_id=trace_id,
        system_status=status,
        steering_applied=steering,
        error=error,
        evidence_ids=ids,
        token_usage=_transcript_usage(transcript.get("token_usage")),
        stop_reason=stop_reason,
        tool_trace_complete=complete,
        model_names=sorted(set(model_names)),
        steering_after_sequence=boundary,
        subagent_roles=list(subagent_roles),
        evidence_roles=list(evidence_roles),
        dialogue=dialogue,
        final_state=final_state,
    )
