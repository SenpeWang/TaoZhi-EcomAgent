"""调研 Host 全链路评测挂架：提交消息、同步执行 Router/Worker Run 并读取交付账本。

graph 级 harness（`harness.py`）仍是 Worker 核心评测的唯一 live/replay 入口；本模块
只补充 Host 维度的真实观测：Router 决定、Mission 身份、Run 阶段、交付状态、独立验收
与操作账本。live 需要可用数据库与正式账号，replay 只解析带来源标记的合成记录，不调用
模型、数据库或追踪 SDK；两者都不改变既有 runner、判定器、指标与报告 schema。

轨迹、证据与 Token 的投影复用 `harness.py` 的既有实现（`_tool_observations`、
`_evidence_ids`、`_transcript_usage`），避免评测侧出现第二套计量口径。
"""

from __future__ import annotations

import math
import os
import time
from contextlib import suppress
from typing import Any
from uuid import uuid4

from taozhi.domain.research_host import (
    AcceptanceOutcome,
    CheckOutcome,
    CheckType,
    DeliveryStatus,
    InputDecision,
    MissionStatus,
    RunPhase,
)

from .harness import (
    AgentRunResult,
    _evidence_ids,
    _tool_observations,
    _transcript_usage,
    _unknown_usage,
)

_OBSERVATION_KEYS = frozenset(
    {
        "route_decision",
        "mission",
        "run",
        "run_phases",
        "delivery",
        "checks",
        "acceptance",
        "operations",
    }
)
_RECORD_KEYS = _OBSERVATION_KEYS | {"case_id", "source", "fixture_version"}
_FAILED_PHASES = frozenset(
    {
        RunPhase.ERROR.value,
        RunPhase.TIMEOUT.value,
        RunPhase.CANCELLED.value,
    }
)
_INPUT_DECISIONS = frozenset(decision.value for decision in InputDecision)
_MISSION_STATUSES = frozenset(status.value for status in MissionStatus)
_RUN_PHASES = frozenset(phase.value for phase in RunPhase)
_DELIVERY_STATUSES = frozenset(status.value for status in DeliveryStatus)
_CHECK_TYPES = frozenset(check.value for check in CheckType)
_CHECK_OUTCOMES = frozenset(outcome.value for outcome in CheckOutcome)
_ACCEPTANCE_OUTCOMES = frozenset(outcome.value for outcome in AcceptanceOutcome)


def _finite_non_negative(value: Any) -> bool:
    """判断取值是否为有限的非负数（布尔值不计入数值）。

    Args:
        value: 待判断的取值。

    Returns:
        是否可当作真实耗时使用。
    """
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _host_token_usage(raw_result: dict) -> dict:
    """解析 Host Run 结果中的真实 Token 计量，缺失时保留未知而不补零。

    Args:
        raw_result: `research_runs.result` 中的执行结果快照。

    Returns:
        与 graph 级 harness 同口径的用量统计。
    """
    usage = raw_result.get("token_usage")
    calls = raw_result.get("model_calls")
    reported = calls if type(calls) is int and calls >= 0 else None
    if usage is None:
        fallback = _unknown_usage()
        fallback["model_calls"] = reported
        return fallback
    if not isinstance(usage, dict):
        raise ValueError("run.result.token_usage 必须是对象")
    known = {key: value for key, value in usage.items() if key in _unknown_usage()}
    parsed = _transcript_usage(known)
    if parsed["model_calls"] is None:
        parsed["model_calls"] = reported
    return parsed


def _host_system_status(run: dict | None, raw_result: dict) -> str:
    """按 Run 终态还原被测系统状态，失败终态不采信结果快照里的自述。

    Args:
        run: 归一化的 Worker Run 观测。
        raw_result: Run 的执行结果快照。

    Returns:
        系统状态字符串；无法判定时返回 UNKNOWN。
    """
    if run is None:
        return "UNKNOWN"
    if run["phase"] in _FAILED_PHASES:
        return "FAILED"
    status = raw_result.get("system_status")
    return status if isinstance(status, str) and status.strip() else "UNKNOWN"


def _host_error(run: dict | None) -> str | None:
    """返回失败 Run 的真实错误分类，成功或中断的 Run 保持无错误。

    Args:
        run: 归一化的 Worker Run 观测。

    Returns:
        错误文本或 None。
    """
    if run is None or run["phase"] not in _FAILED_PHASES:
        return None
    return run.get("error") or run["phase"]


def _validate_observation(observation: Any) -> None:
    """校验 Host 观测的字段、枚举与跨字段一致性，拒绝无法判定的结构。

    Args:
        observation: 由 live 网关或合成回放记录归一化出的观测对象。

    Raises:
        ValueError: 观测包含未登记字段、非法枚举或自相矛盾的组合。
    """
    if not isinstance(observation, dict):
        raise ValueError("Host 观测必须是对象")
    unknown = set(observation) - _OBSERVATION_KEYS
    if unknown:
        raise ValueError(f"Host 观测包含未登记字段：{sorted(unknown)}")
    route = observation.get("route_decision")
    if route is not None and route not in _INPUT_DECISIONS:
        raise ValueError("route_decision 必须是已登记的 Router 决定")
    mission = observation.get("mission")
    if mission is not None:
        if not isinstance(mission, dict) or set(mission) != {"mission_id", "status"}:
            raise ValueError("mission 必须是含 mission_id 与 status 的对象")
        if not isinstance(mission["mission_id"], str) or not mission["mission_id"].strip():
            raise ValueError("mission_id 必须是非空字符串")
        if mission["status"] not in _MISSION_STATUSES:
            raise ValueError("mission.status 必须是已登记的 Mission 状态")
    run = observation.get("run")
    phases = observation.get("run_phases")
    if run is None:
        if phases not in (None, []):
            raise ValueError("没有 Run 时不能给出 run_phases")
    else:
        if not isinstance(run, dict) or set(run) - {"run_id", "phase", "error", "result"}:
            raise ValueError("run 必须是含 run_id/phase/error/result 的对象")
        if not isinstance(run.get("run_id"), str) or not run["run_id"].strip():
            raise ValueError("run.run_id 必须是非空字符串")
        if run.get("phase") not in _RUN_PHASES:
            raise ValueError("run.phase 必须是已登记的 Run 阶段")
        if run.get("result") is None or not isinstance(run.get("result"), dict):
            raise ValueError("run.result 必须是对象")
        if not isinstance(run.get("error", ""), str):
            raise ValueError("run.error 必须是字符串")
        if mission is None:
            raise ValueError("Worker Run 必须绑定对应 Mission")
        if not isinstance(phases, list) or not phases:
            raise ValueError("有 Run 时必须给出非空的 run_phases")
        for phase in phases:
            if phase not in _RUN_PHASES:
                raise ValueError("run_phases 含未登记的 Run 阶段")
        if len(set(phases)) != len(phases):
            raise ValueError("run_phases 不能重复")
        if phases[-1] != run["phase"]:
            raise ValueError("run_phases 的最后阶段必须等于 Run 终态")
    delivery = observation.get("delivery")
    if delivery is not None:
        if mission is None:
            raise ValueError("delivery 必须有对应 Mission")
        if not isinstance(delivery, dict) or set(delivery) != {"status"}:
            raise ValueError("delivery 必须是仅含 status 的对象")
        if delivery["status"] not in _DELIVERY_STATUSES:
            raise ValueError("delivery.status 必须是已登记的交付状态")
    checks = observation.get("checks", [])
    if not isinstance(checks, list):
        raise ValueError("checks 必须是数组")
    for check in checks:
        if not isinstance(check, dict) or set(check) != {"check_type", "outcome"}:
            raise ValueError("检查回执必须是含 check_type 与 outcome 的对象")
        if check["check_type"] not in _CHECK_TYPES:
            raise ValueError("check_type 必须是已登记的检查类型")
        if check["outcome"] not in _CHECK_OUTCOMES:
            raise ValueError("检查结果必须是 pass/fail/unknown")
    if checks and mission is None:
        raise ValueError("检查回执必须有对应 Mission")
    if delivery is not None and not checks:
        raise ValueError("交付必须携带自检回执")
    acceptance = observation.get("acceptance")
    if acceptance is not None:
        if not isinstance(acceptance, dict) or set(acceptance) != {"outcome"}:
            raise ValueError("acceptance 必须是仅含 outcome 的对象")
        if acceptance["outcome"] not in _ACCEPTANCE_OUTCOMES:
            raise ValueError("验收结果必须是 pass/fail/unknown")
        if delivery is None:
            raise ValueError("独立验收必须绑定已观测的交付")
    operations = observation.get("operations", [])
    if not isinstance(operations, list):
        raise ValueError("operations 必须是数组")
    for operation in operations:
        if (
            not isinstance(operation, dict)
            or set(operation) != {"tool_name"}
            or not isinstance(operation["tool_name"], str)
            or not operation["tool_name"].strip()
        ):
            raise ValueError("操作账本条目必须给出非空 tool_name")
    if operations and mission is None:
        raise ValueError("操作账本必须有对应 Mission")
    if mission is not None and "operations" not in observation:
        raise ValueError("有 Mission 时必须给出操作账本观测")


def _project_host_observation(
    case: dict, observation: dict, *, elapsed: float | None
) -> AgentRunResult:
    """把 Host 观测投影为与 graph 级 harness 相同的运行结果。

    Args:
        case: 单条用例定义。
        observation: 已归一化的 Host 观测。
        elapsed: 网关执行的实测耗时；结果快照自带耗时优先。

    Returns:
        含 Host 维度字段的运行结果。

    Raises:
        ValueError: 观测结构非法。
    """
    _validate_observation(observation)
    run = observation.get("run")
    raw_result = dict(run.get("result") or {}) if run is not None else {}
    subagents = raw_result.get("subagents")
    trace_complete = isinstance(subagents, list) and all(
        isinstance(agent, dict) and isinstance(agent.get("tools"), list) for agent in subagents
    )
    tool_calls: list[dict] = []
    subagent_roles: list[str] = []
    if isinstance(subagents, list):
        subagent_roles = sorted(
            {
                str(agent.get("role"))
                for agent in subagents
                if isinstance(agent, dict) and agent.get("role")
            }
        )
        try:
            tool_calls = _tool_observations(subagents)
        except (KeyError, TypeError):
            trace_complete = False
            tool_calls = []
    evidence_pool = raw_result.get("evidence_pool")
    evidence_ids = _evidence_ids(evidence_pool) if isinstance(evidence_pool, list) else None
    evidence_roles = (
        sorted(
            {
                str(item.get("role"))
                for item in evidence_pool
                if isinstance(item, dict) and item.get("role")
            }
        )
        if isinstance(evidence_pool, list)
        else []
    )
    report = raw_result.get("report") if isinstance(raw_result.get("report"), str) else ""
    observed_elapsed = raw_result.get("elapsed")
    total_elapsed = observed_elapsed if _finite_non_negative(observed_elapsed) else elapsed
    stop_reason = raw_result.get("stop_reason")
    trace_id = raw_result.get("trace_id")
    mission = observation.get("mission")
    phases = observation.get("run_phases")
    delivery = observation.get("delivery")
    acceptance = observation.get("acceptance")
    operations = observation.get("operations", [])
    return AgentRunResult(
        report=report,
        system_status=_host_system_status(run, raw_result),
        tool_calls=tool_calls,
        subagents_count=len(subagents) if isinstance(subagents, list) else None,
        elapsed=total_elapsed,
        trace_id=trace_id if isinstance(trace_id, str) else "",
        steering_applied=False,
        error=_host_error(run),
        evidence_ids=evidence_ids,
        token_usage=_host_token_usage(raw_result),
        stop_reason=stop_reason if isinstance(stop_reason, str) else None,
        tool_trace_complete=trace_complete,
        model_names=[],
        subagent_roles=subagent_roles,
        evidence_roles=evidence_roles,
        route_decision=observation.get("route_decision"),
        mission_id=mission["mission_id"] if mission is not None else None,
        run_phases=list(phases) if phases else None,
        delivery_status=delivery["status"] if delivery is not None else None,
        acceptance_outcome=acceptance["outcome"] if acceptance is not None else None,
        operation_count=len(operations) if mission is not None else None,
    )


def replay_host_record(case: dict, record: dict) -> AgentRunResult:
    """校验并重评带来源标记的 Host 合成记录，不调用模型、数据库或追踪 SDK。

    Args:
        case: 待评分用例；其 `id` 必须与记录一致。
        record: 合成 Host 观测记录，含 `case_id`、`source` 与观测字段。

    Returns:
        投影后的运行结果。

    Raises:
        ValueError: 记录未标记合成来源、用例身份不符或观测结构非法。
    """
    if not isinstance(record, dict):
        raise ValueError("Host 回放记录必须是对象")
    unknown = set(record) - _RECORD_KEYS
    if unknown:
        raise ValueError(f"回放记录包含未登记字段：{sorted(unknown)}")
    if record.get("source") != "synthetic_host":
        raise ValueError("回放记录必须声明 synthetic_host 来源")
    if record.get("case_id") != case.get("id"):
        raise ValueError("记录中的 case_id 必须匹配待评分用例")
    if "fixture_version" in case and (
        type(record.get("fixture_version")) is not int
        or record["fixture_version"] != case["fixture_version"]
    ):
        raise ValueError("记录与用例的合成证据版本不匹配")
    observation = {key: record[key] for key in _OBSERVATION_KEYS if key in record}
    return _project_host_observation(case, observation, elapsed=None)


class LiveHostGateway:
    """真实 Host 执行网关：数据库加载正式账号主体，经 Host 用例服务同步执行 Run。"""

    def __init__(self, *, username: str | None = None) -> None:
        """初始化网关并记录评测账号。

        Args:
            username: 数据库中的评测账号名；缺省取 `ECOM_EVAL_HOST_USERNAME` 或 `owner`。
        """
        self.username = username or os.environ.get("ECOM_EVAL_HOST_USERNAME") or "owner"
        self._store: Any = None
        self._principal: Any = None

    def _runtime(self) -> Any:
        """延迟装配组合根并返回调研数据端口。

        Returns:
            已配置的 research store。
        """
        if self._store is None:
            from taozhi.domain.interfaces.ports import get_research_store
            from taozhi.interface.container import bootstrap_runtime

            bootstrap_runtime(worker=True)
            self._store = get_research_store()
        return self._store

    def _load_principal(self) -> Any:
        """按配置租户与账号名加载权限主体。

        Returns:
            可用于 Host 用例服务的 Principal。

        Raises:
            ValueError: 数据库中不存在该账号。
        """
        if self._principal is None:
            from taozhi.config import load_config

            store = self._runtime()
            with store.connection() as conn:
                user_id = store.research_host.active_user_id(
                    conn, load_config().tenant_code, self.username
                )
                if user_id is None:
                    raise ValueError(f"数据库中不存在可用的评测账号：{self.username}")
                self._principal = store.access.load_principal(conn, user_id)
        return self._principal

    def submit(self, case: dict) -> dict:
        """提交一条用例消息并返回路由身份。

        Args:
            case: 单条用例定义。

        Returns:
            含 conversation_id/thread_id/run_id/message_id 的路由身份。
        """
        store = self._runtime()
        principal = self._load_principal()
        from taozhi.application.research.host import service as host_service

        return host_service.submit_user_message(
            store,
            principal,
            conversation_id="",
            content=case["prompt"],
            request_id=f"eval_host_{uuid4().hex}",
        )

    def execute(self, identity: dict) -> dict:
        """同步执行 Router Run 与本次派工的 Worker Run，返回归一化观测。

        网关吞掉 Worker Run 的异常：执行层已把失败终态写入 Run 与事件，
        观测据实上报，不能在评测侧伪造成功交付。

        Args:
            identity: `submit` 返回的路由身份。

        Returns:
            归一化的 Host 观测。
        """
        store = self._runtime()
        from taozhi.application.research.host import service as host_service

        host_service.run_research_job(store, self._job(identity["run_id"]))
        worker_run_id = self._pending_worker_run(identity["conversation_id"])
        if worker_run_id is not None:
            with suppress(Exception):
                host_service.run_research_job(store, self._job(worker_run_id))
        return self._observe(identity, worker_run_id)

    def _job(self, run_id: str) -> dict:
        """读取 Run 绑定的后台 Job 供同步执行。

        Args:
            run_id: 调研 Run 编号。

        Returns:
            Job 记录。

        Raises:
            ValueError: Run 不存在或未绑定可执行 Job。
        """
        store = self._runtime()
        with store.connection() as conn:
            run = store.research_host.get_run(conn, run_id)
            if run is None:
                raise ValueError("找不到待执行的调研 Run")
            job = store.job_repo.get_job_by_id(conn, run["job_id"]) if run.get("job_id") else None
        if job is None:
            raise ValueError("调研 Run 缺少可执行的后台 Job")
        return job

    def _pending_worker_run(self, conversation_id: str) -> str | None:
        """在会话的最新 Mission 中查找等待执行的 Worker Run。

        Args:
            conversation_id: 会话编号。

        Returns:
            Worker Run 编号；路由未派工时返回 None。
        """
        store = self._runtime()
        principal = self._load_principal()
        phases = (RunPhase.QUEUED.value, RunPhase.SUBMITTED.value)
        with store.connection() as conn:
            missions = store.research_host.list_missions(
                conn,
                tenant_id=principal.tenant_id,
                owner_id=principal.id,
                conversation_id=conversation_id,
            )
            for mission in missions:
                for run in store.research_host.list_runs(conn, mission_id=mission["id"], limit=20):
                    if run["phase"] not in phases:
                        continue
                    job = (
                        store.job_repo.get_job_by_id(conn, run["job_id"])
                        if run.get("job_id")
                        else None
                    )
                    payload = (job or {}).get("payload") or {}
                    if str(payload.get("run_kind") or "") == "worker":
                        return run["id"]
        return None

    def _run_phases(self, run: dict, events: list[dict]) -> list[str]:
        """从线程事件流还原 Run 的真实阶段序列，缺失时只补当前终态。

        Args:
            run: Worker Run 记录。
            events: 该 Run 所在线程的事件列表。

        Returns:
            去重且保持时序的 Run 阶段列表。
        """
        phases: list[str] = []
        for event in events:
            payload = event.get("payload") or {}
            if event.get("event_type") != "run_state":
                continue
            if str(payload.get("run_id") or "") != run["id"]:
                continue
            phase = str(payload.get("phase") or "")
            if phase and (not phases or phases[-1] != phase):
                phases.append(phase)
        if not phases or phases[-1] != run["phase"]:
            phases.append(run["phase"])
        return phases

    def _observe(self, identity: dict, worker_run_id: str | None) -> dict:
        """读取 Mission 卡片、Run 结果与交付/检查/验收/账本并归一化。

        停止与追问路由记录的目标 Mission 优先于会话最新 Mission，避免把观测挂到
        错误任务上。

        Args:
            identity: `submit` 返回的路由身份。
            worker_run_id: 本次执行的 Worker Run 编号；路由未派工时为 None。

        Returns:
            归一化的 Host 观测。

        Raises:
            ValueError: 已登记的 Router 决定不在领域枚举内，或目标 Mission 越权。
        """
        store = self._runtime()
        principal = self._load_principal()
        with store.connection() as conn:
            decision_row = store.research_host.latest_input_decision(conn, identity["message_id"])
            target_mission_id = str(decision_row.get("mission_id") or "") if decision_row else ""
            mission = (
                store.research_host.get_mission(conn, target_mission_id)
                if target_mission_id
                else None
            )
            if mission is None:
                missions = store.research_host.list_missions(
                    conn,
                    tenant_id=principal.tenant_id,
                    owner_id=principal.id,
                    conversation_id=identity["conversation_id"],
                )
                mission = missions[0] if missions else None
            if mission is not None and mission.get("owner_id") not in (None, principal.id):
                raise ValueError("观测到的 Mission 不属于当前评测主体")
            run = store.research_host.get_run(conn, worker_run_id) if worker_run_id else None
            events = store.research_host.list_events(conn, run["thread_id"]) if run else []
            delivery = store.research_host.latest_delivery(conn, mission["id"]) if mission else None
            checks = store.research_host.list_checks(conn, mission["id"]) if mission else []
            acceptance = (
                store.research_host.latest_acceptance(conn, delivery["id"]) if delivery else None
            )
            operations = (
                store.research_host.list_operations(conn, mission["id"], limit=1000)
                if mission
                else []
            )
        route_decision = None
        if decision_row is not None:
            route_decision = str(decision_row.get("decision") or "")
            if route_decision not in _INPUT_DECISIONS:
                raise ValueError("已登记的 Router 决定不在领域枚举内")
        return {
            "route_decision": route_decision,
            "mission": (
                {"mission_id": mission["id"], "status": mission["status"]} if mission else None
            ),
            "run": (
                {
                    "run_id": run["id"],
                    "phase": run["phase"],
                    "error": str(run.get("error") or ""),
                    "result": dict(run.get("result") or {}),
                }
                if run
                else None
            ),
            "run_phases": self._run_phases(run, events) if run else None,
            "delivery": {"status": delivery["status"]} if delivery else None,
            "checks": [
                {"check_type": row["check_type"], "outcome": row["outcome"]} for row in checks
            ],
            "acceptance": {"outcome": acceptance["outcome"]} if acceptance else None,
            "operations": [{"tool_name": str(row.get("tool_name") or "")} for row in operations],
        }


class HostEvalHarness:
    """从 Host 全链路入口执行单条用例；测试可注入网关替身而不依赖数据库。"""

    def __init__(self, *, gateway: Any | None = None) -> None:
        """初始化 Host 全链路挂架。

        Args:
            gateway: 提供 submit/execute 的网关；缺省使用真实组合根网关。
        """
        self.gateway = gateway if gateway is not None else LiveHostGateway()

    def run(self, case: dict) -> AgentRunResult:
        """对单条用例执行一次 Host 全链路调研并返回结构化结果。

        Args:
            case: 单条用例定义。

        Returns:
            含 Host 维度字段的运行结果；网关失败时只记录错误类型，不补造结果。

        Raises:
            ValueError: 用例要求 graph 级合成记录，或要求 Host 尚不支持的运行中干预。
        """
        if case.get("execution_mode") == "synthetic_trace_regrade":
            raise ValueError("此用例需要 Host 合成执行记录，请使用回放入口")
        if case.get("steering"):
            raise ValueError("Host 全链路挂架尚不支持运行中干预，请使用 graph 级 harness")
        started = time.perf_counter()
        try:
            identity = self.gateway.submit(case)
            observation = self.gateway.execute(identity)
            result = _project_host_observation(
                case, observation, elapsed=time.perf_counter() - started
            )
        except Exception as exc:
            result = AgentRunResult(
                report="",
                system_status="FAILED",
                error=type(exc).__name__,
                tool_trace_complete=False,
            )
            result.elapsed = time.perf_counter() - started
        return result

    @staticmethod
    def replay(case: dict, record: dict) -> AgentRunResult:
        """重评单条带来源标记的 Host 合成记录。

        Args:
            case: 待评分用例。
            record: 合成 Host 观测记录。

        Returns:
            投影后的运行结果。
        """
        return replay_host_record(case, record)
