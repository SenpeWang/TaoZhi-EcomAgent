"""Host 全链路挂架：live 编排替身、观测投影与合成回放契约。"""

from __future__ import annotations

import time
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from evals.agent_eval.harness import AgentEvalHarness, AgentRunResult
from evals.agent_eval.host_harness import (
    HostEvalHarness,
    LiveHostGateway,
    _project_host_observation,
    replay_host_record,
)
from evals.agent_eval.judges import evaluate_case
from evals.agent_eval.reporting import case_record, group_metrics

HOST_FIELDS = (
    "route_decision",
    "mission_id",
    "run_phases",
    "delivery_status",
    "acceptance_outcome",
    "operation_count",
)

CASE = {
    "id": "HOST-SYN-01",
    "name": "Host 全链路合成用例",
    "prompt": "调研合成型号 MC-500 的价格与竞品",
    "suite": "benchmark",
}

REPORT = (
    "# 合成市场调研\n\n"
    "## 概况\nMC-500 膜切机在合成语料中的主流报价为 120mm 切幅机型，"
    "需求集中在中小加工厂，渠道以电商与线下经销为主。\n\n"
    "## 供应链\n合成资料显示主要成本来自刀模与电机，交付周期受备件库存影响，"
    "需关注供应商的稳定供货能力。\n\n"
    "## 建议\n建议先小批量验证再扩大采购，并把报价与交期写入合同条款。\n"
)

CHECKS = [
    {"check_type": "citation_grounded", "outcome": "pass"},
    {"check_type": "numbers_supported", "outcome": "pass"},
    {"check_type": "tool_trace_complete", "outcome": "pass"},
    {"check_type": "report_sections", "outcome": "pass"},
    {"check_type": "evidence_coverage", "outcome": "pass"},
]

RUN_RESULT = {
    "report": REPORT,
    "system_status": "COMPLETED",
    "elapsed": 12.5,
    "trace_id": "a" * 32,
    "stop_reason": "completed",
    "model_calls": 9,
    "subagents": [
        {
            "role": "research.market_intelligence",
            "status": "completed",
            "tools": [
                {
                    "name": "search_web",
                    "parameters": {"query": "MC-500"},
                    "dispatched": True,
                    "status": "ok",
                    "data_count": 3,
                    "result_summary": "3 条结果",
                }
            ],
        }
    ],
    "evidence_pool": [
        {
            "evidence_id": "ev_1",
            "role": "research.market_intelligence",
            "status": "ok",
            "summary": "主流报价 120mm 切幅",
            "platform_items": {"web": [{"url": "https://example.com/a"}]},
        }
    ],
}


def _observation(**overrides: object) -> dict:
    """构造一份完整 Host 观测，并按需覆盖顶层字段。

    Args:
        overrides: 需要替换或补充的顶层字段。

    Returns:
        归一化的 Host 观测。
    """
    observation = {
        "route_decision": "accept",
        "mission": {"mission_id": "mission_1", "status": "completed"},
        "run": {
            "run_id": "run_worker",
            "phase": "succeeded",
            "error": "",
            "result": dict(RUN_RESULT),
        },
        "run_phases": ["submitted", "running", "succeeded"],
        "delivery": {"status": "ready"},
        "checks": [dict(check) for check in CHECKS],
        "acceptance": {"outcome": "pass"},
        "operations": [{"tool_name": "search_web"}],
    }
    observation.update(overrides)
    return observation


def _record(**overrides: object) -> dict:
    """构造一份合法的 Host 合成回放记录。

    Args:
        overrides: 需要替换或补充的顶层字段。

    Returns:
        含合成来源与用例身份的观测记录。
    """
    return {"case_id": CASE["id"], "source": "synthetic_host", **_observation(), **overrides}


class _FakeGateway:
    """记录调用顺序并返回预置观测的 Host 网关替身。"""

    def __init__(
        self,
        observation: dict | None = None,
        *,
        submit_error: Exception | None = None,
        execute_error: Exception | None = None,
    ) -> None:
        """初始化替身网关。

        Args:
            observation: `execute` 返回的观测。
            submit_error: 提交阶段抛出的异常。
            execute_error: 执行阶段抛出的异常。
        """
        self.observation = observation
        self.submit_error = submit_error
        self.execute_error = execute_error
        self.submitted: dict | None = None
        self.identity: dict | None = None

    def submit(self, case: dict) -> dict:
        """记录提交的用例并返回合成路由身份。

        Args:
            case: 待评测用例。

        Returns:
            路由身份。
        """
        self.submitted = case
        if self.submit_error is not None:
            raise self.submit_error
        return {
            "conversation_id": "conv_1",
            "thread_id": "thread_1",
            "run_id": "run_router",
            "message_id": "msg_1",
        }

    def execute(self, identity: dict) -> dict:
        """记录路由身份并返回预置观测。

        Args:
            identity: `submit` 返回的路由身份。

        Returns:
            预置的 Host 观测。
        """
        self.identity = identity
        if self.execute_error is not None:
            raise self.execute_error
        assert self.observation is not None
        return self.observation


def test_host_observation_projects_route_mission_delivery_acceptance_and_ledger():
    """Host 全链路观测投影为路由、Mission、阶段、交付、验收与账本字段。"""
    gateway = _FakeGateway(_observation())
    result = HostEvalHarness(gateway=gateway).run(CASE)
    assert gateway.submitted == CASE
    assert gateway.identity["run_id"] == "run_router"
    assert result.route_decision == "accept"
    assert result.mission_id == "mission_1"
    assert result.run_phases == ["submitted", "running", "succeeded"]
    assert result.delivery_status == "ready"
    assert result.acceptance_outcome == "pass"
    assert result.operation_count == 1
    assert result.system_status == "COMPLETED"
    assert result.error is None
    assert result.report == REPORT
    assert result.trace_id == "a" * 32
    assert result.elapsed == 12.5
    assert result.subagents_count == 1
    assert result.subagent_roles == ["research.market_intelligence"]
    assert result.evidence_ids == ["ev_1", "https://example.com/a"]
    assert result.tool_trace_complete
    assert [call["tool_name"] for call in result.tool_calls] == ["search_web"]
    assert result.token_usage == {
        "model_calls": 9,
        "measured_calls": 0,
        "prompt_tokens": None,
        "completion_tokens": None,
    }


def test_observed_token_usage_is_preserved_and_not_rounded():
    """Run 结果携带实测 Token 时按 harness 同口径保留，不补零也不改写。"""
    raw = dict(RUN_RESULT)
    raw["token_usage"] = {
        "model_calls": 4,
        "measured_calls": 3,
        "prompt_tokens": 1200,
        "completion_tokens": 340,
    }
    result = HostEvalHarness(
        gateway=_FakeGateway(
            _observation(
                run={"run_id": "run_worker", "phase": "succeeded", "error": "", "result": raw}
            )
        )
    ).run(CASE)
    assert result.token_usage == {
        "model_calls": 4,
        "measured_calls": 3,
        "prompt_tokens": 1200,
        "completion_tokens": 340,
    }


def test_routing_only_observation_keeps_host_fields_unknown():
    """路由只忽略或反问时没有 Worker Run，Host 字段保持未知而不是伪造交付。"""
    observation = {
        "route_decision": "ignore",
        "mission": None,
        "run": None,
        "run_phases": None,
        "delivery": None,
        "checks": [],
        "acceptance": None,
        "operations": [],
    }
    result = HostEvalHarness(gateway=_FakeGateway(observation)).run(CASE)
    assert result.route_decision == "ignore"
    assert result.mission_id is None
    assert result.run_phases is None
    assert result.delivery_status is None
    assert result.acceptance_outcome is None
    assert result.operation_count is None
    assert result.report == ""
    assert result.system_status == "UNKNOWN"
    assert not result.tool_trace_complete
    assert result.token_usage["model_calls"] is None


def test_failed_worker_run_reports_real_error_without_delivery():
    """Worker 失败终态只上报真实错误与零账本，不产生交付或验收。"""
    observation = _observation(
        run={"run_id": "run_worker", "phase": "error", "error": "模型调用超时", "result": {}},
        run_phases=["submitted", "running", "error"],
        delivery=None,
        checks=[],
        acceptance=None,
        operations=[],
    )
    result = HostEvalHarness(gateway=_FakeGateway(observation)).run(CASE)
    assert result.system_status == "FAILED"
    assert result.error == "模型调用超时"
    assert result.report == ""
    assert result.delivery_status is None
    assert result.acceptance_outcome is None
    assert result.operation_count == 0
    assert not result.tool_trace_complete


@pytest.mark.parametrize("error", [RuntimeError("提交失败"), TimeoutError("执行超时")])
def test_gateway_failures_are_typed_without_fabricated_host_fields(error):
    """网关提交或执行失败时记录异常类型，Host 字段保持未知。

    Args:
        error: 注入的网关异常。
    """
    gateway = _FakeGateway(
        _observation(),
        submit_error=error if isinstance(error, RuntimeError) else None,
        execute_error=error if isinstance(error, TimeoutError) else None,
    )
    result = HostEvalHarness(gateway=gateway).run(CASE)
    assert result.system_status == "FAILED"
    assert result.error == type(error).__name__
    assert result.report == ""
    assert result.route_decision is None and result.mission_id is None
    assert result.elapsed is not None and result.elapsed >= 0
    assert not result.tool_trace_complete


def test_host_harness_rejects_steering_and_graph_synthetic_cases():
    """Host 挂架不冒充尚未支持的运行中干预，也不吞掉 graph 级合成用例。"""
    with pytest.raises(ValueError, match="运行中干预"):
        HostEvalHarness(gateway=_FakeGateway(_observation())).run(
            {**CASE, "steering": ["只查新型号"]}
        )
    with pytest.raises(ValueError, match="合成执行记录"):
        HostEvalHarness(gateway=_FakeGateway(_observation())).run(
            {**CASE, "execution_mode": "synthetic_trace_regrade"}
        )


def test_replay_host_record_projects_marked_synthetic_observation():
    """带合成来源标记的 Host 记录可离线重评，字段与 live 投影一致。"""
    replayed = HostEvalHarness.replay(CASE, _record())
    live = HostEvalHarness(gateway=_FakeGateway(_observation())).run(CASE)
    for field in HOST_FIELDS + (
        "report",
        "system_status",
        "trace_id",
        "evidence_ids",
        "tool_trace_complete",
        "token_usage",
    ):
        assert getattr(replayed, field) == getattr(live, field), field
    assert replayed.elapsed == 12.5


def test_replay_host_record_requires_synthetic_provenance_and_case_identity():
    """回放记录必须标记合成来源，且用例身份一致；未登记字段直接拒绝。"""
    with pytest.raises(ValueError, match="synthetic_host"):
        replay_host_record(CASE, _record(source="live"))
    with pytest.raises(ValueError, match="case_id"):
        replay_host_record(CASE, _record(case_id="HOST-OTHER"))
    with pytest.raises(ValueError, match="未登记字段"):
        replay_host_record(CASE, {**_record(), "unexpected": 1})
    record = _record()
    del record["source"]
    with pytest.raises(ValueError, match="synthetic_host"):
        replay_host_record(CASE, record)


def test_replay_host_record_checks_fixture_version_against_case():
    """用例声明合成夹具版本时，回放记录的版本必须一致。"""
    case = {**CASE, "fixture_version": 2}
    replay_host_record(case, _record(fixture_version=2))
    with pytest.raises(ValueError, match="合成证据版本"):
        replay_host_record(case, _record(fixture_version=1))
    with pytest.raises(ValueError, match="合成证据版本"):
        replay_host_record(case, _record())


def _mutate_run(**changes: object):
    """返回替换 run 内字段的变异函数。

    Args:
        changes: run 字段的覆盖值。

    Returns:
        接受记录并返回新记录的变异函数。
    """

    def apply(record: dict) -> dict:
        """生成 run 字段被覆盖后的新记录。

        Args:
            record: 原记录。

        Returns:
            变异后的记录。
        """
        return {**record, "run": {**record["run"], **changes}}

    return apply


def _drop(key: str):
    """返回删除顶层字段的变异函数。

    Args:
        key: 待删除字段名。

    Returns:
        接受记录并返回新记录的变异函数。
    """

    def apply(record: dict) -> dict:
        """生成删除指定字段后的新记录。

        Args:
            record: 原记录。

        Returns:
            变异后的记录。
        """
        return {key_: value for key_, value in record.items() if key_ != key}

    return apply


@pytest.mark.parametrize(
    "mutator",
    [
        _mutate_run(phase="done"),
        lambda record: {**record, "run": None},
        _mutate_run(result=None),
        lambda record: {**record, "unknown_observation": None},
        lambda record: {**record, "route_decision": "assign_mission"},
        lambda record: {**record, "run_phases": ["submitted", "running"]},
        lambda record: {**record, "run_phases": []},
        lambda record: {**record, "run_phases": ["submitted", "submitted", "succeeded"]},
        _drop("run_phases"),
        lambda record: {**record, "delivery": {"status": "success"}},
        lambda record: {**record, "checks": [{"check_type": "unknown_check", "outcome": "pass"}]},
        lambda record: {
            **record,
            "checks": [{"check_type": "citation_grounded", "outcome": "passed"}],
        },
        _drop("checks"),
        lambda record: {**record, "acceptance": {"outcome": "ok"}},
        _drop("delivery"),
        lambda record: {**record, "operations": [{"name": "search_web"}]},
        _drop("operations"),
        lambda record: {**record, "mission": None},
        lambda record: {**record, "mission": {"mission_id": "", "status": "completed"}},
        lambda record: {**record, "mission": {"mission_id": "mission_1", "status": "done"}},
    ],
)
def test_replay_host_record_rejects_malformed_observations(mutator):
    """观测字段非法或跨字段矛盾时，回放必须在评分前失败。

    Args:
        mutator: 把合法记录变异为非法记录的测试函数。
    """
    with pytest.raises(ValueError):
        replay_host_record(CASE, mutator(_record()))


def test_host_fields_stay_out_of_the_existing_report_schema():
    """Host 维度字段不进入既有报告 schema，graph 级结果与判定口径保持不变。"""
    host_result = HostEvalHarness(gateway=_FakeGateway(_observation())).run(CASE)
    case = {**CASE, "min_chars": 80}
    record = case_record(case, host_result, evaluate_case(case, host_result))
    graph_result = AgentRunResult(
        report=host_result.report,
        system_status=host_result.system_status,
        tool_calls=host_result.tool_calls,
        subagents_count=host_result.subagents_count,
        elapsed=host_result.elapsed,
        trace_id=host_result.trace_id,
        evidence_ids=host_result.evidence_ids,
        token_usage=host_result.token_usage,
        stop_reason=host_result.stop_reason,
        tool_trace_complete=host_result.tool_trace_complete,
        subagent_roles=host_result.subagent_roles,
        evidence_roles=host_result.evidence_roles,
    )
    graph_record = case_record(case, graph_result, evaluate_case(case, graph_result))
    assert set(record) == set(graph_record)
    assert not any(field in record for field in HOST_FIELDS)
    assert record["status"] == "passed"
    assert group_metrics([record])["selected"] == 1


def test_graph_harness_leaves_optional_host_fields_unknown():
    """既有 graph 级 harness 不产生 Host 维度取值，可选字段默认保持未知。"""
    result = AgentEvalHarness(
        execute=lambda **_: {"report": "合成回答", "system_status": "COMPLETED"}
    ).run(CASE)
    for field in HOST_FIELDS:
        assert getattr(result, field) is None


def test_run_phases_are_restored_from_events_and_append_current_phase():
    """事件流给出真实阶段序列；事件缺失时只补当前终态，不臆造中间阶段。"""
    gateway = LiveHostGateway(username="owner")
    run = {"id": "run_worker", "phase": "succeeded"}
    events = [
        {"event_type": "stage", "payload": {"run_id": "run_worker", "phase": "running"}},
        {"event_type": "run_state", "payload": {"run_id": "run_worker", "phase": "submitted"}},
        {"event_type": "run_state", "payload": {"run_id": "run_router", "phase": "succeeded"}},
        {"event_type": "run_state", "payload": {"run_id": "run_worker", "phase": "running"}},
        {"event_type": "run_state", "payload": {"run_id": "run_worker", "phase": "running"}},
    ]
    assert gateway._run_phases(run, events) == ["submitted", "running", "succeeded"]
    assert gateway._run_phases(run, []) == ["succeeded"]


class _HostRepoFake:
    """调研 Host 仓储替身：返回固定的 Mission、Run、事件与账本。"""

    def list_missions(self, conn, *, tenant_id, owner_id, conversation_id=None):
        """返回固定 Mission 列表。"""
        return [{"id": "mission_1", "status": "completed"}]

    def get_mission(self, conn, mission_id, for_update=False):
        """返回路由记录指向的目标 Mission。"""
        return {"id": mission_id, "status": "stopped", "owner_id": "user_owner"}

    def get_run(self, conn, run_id, for_update=False):
        """返回固定 Worker Run。"""
        return {
            "id": "run_worker",
            "thread_id": "thread_1",
            "phase": "succeeded",
            "error": "",
            "result": {"report": "合成报告", "model_calls": 2},
        }

    def list_events(self, conn, thread_id, after_id=0, limit=200):
        """返回含真实阶段事件的线程事件。"""
        return [
            {"event_type": "stage", "payload": {"run_id": "run_worker", "stage": "采集"}},
            {"event_type": "run_state", "payload": {"run_id": "run_worker", "phase": "submitted"}},
            {"event_type": "run_state", "payload": {"run_id": "run_worker", "phase": "running"}},
            {"event_type": "run_state", "payload": {"run_id": "run_worker", "phase": "succeeded"}},
        ]

    def latest_delivery(self, conn, mission_id, for_update=False):
        """返回 ready 交付。"""
        return {"id": "delivery_1", "status": "ready"}

    def list_checks(self, conn, mission_id, run_id=None):
        """返回单条检查回执。"""
        return [{"check_type": "citation_grounded", "outcome": "pass"}]

    def latest_acceptance(self, conn, delivery_id):
        """返回通过验收。"""
        return {"outcome": "pass"}

    def list_operations(self, conn, mission_id, limit=200):
        """返回两条工具操作账本。"""
        return [{"tool_name": "search_web"}, {"tool_name": "search_1688"}]

    def list_runs(self, conn, *, mission_id=None, thread_id=None, limit=20):
        """返回一个已成功 Run 与一个等待执行的 Worker Run。"""
        return [
            {"id": "run_old", "phase": "succeeded", "job_id": "job_router"},
            {"id": "run_worker", "phase": "submitted", "job_id": "job_worker"},
        ]

    def active_user_id(self, conn, tenant_code, username):
        """返回固定评测账号编号。"""
        return "user_owner"

    def latest_input_decision(self, conn, source_message_id):
        """返回预置的路由输入决定。"""
        return getattr(self, "decision", None)


class _JobRepoFake:
    """后台 Job 仓储替身：按编号区分 Router 与 Worker 派工。"""

    def get_job_by_id(self, conn, job_id, for_update=False):
        """返回带 run_kind 的 Job 记录。"""
        run_kind = "worker" if job_id == "job_worker" else "router"
        return {"id": job_id, "payload": {"run_kind": run_kind}}


class _LiveStoreFake:
    """最小调研数据端口替身：提供 live 网关读取路径所需仓储与事务。"""

    def __init__(self, *, decision: dict | None = None) -> None:
        """初始化替身端口。

        Args:
            decision: 输入决定查询返回的行。
        """
        self.research_host = _HostRepoFake()
        self.research_host.decision = decision
        self.job_repo = _JobRepoFake()
        self.access = SimpleNamespace(
            load_principal=lambda conn, user_id: {"principal_id": user_id}
        )
        self.queries: list[tuple] = []

    def connection(self):
        """返回不打开真实数据库的事务上下文。"""
        return nullcontext(object())


def test_live_gateway_selects_submitted_worker_run_only():
    """live 网关只同步执行已提交且 payload 声明 worker 的 Run。"""
    gateway = LiveHostGateway()
    gateway._store = _LiveStoreFake()
    gateway._principal = SimpleNamespace(tenant_id="tenant_test", id="user_owner")
    assert gateway._pending_worker_run("conv_1") == "run_worker"


def test_live_gateway_job_lookup_rejects_missing_run_or_job():
    """Run 不存在或未绑定 Job 时同步执行入口直接失败，不继续调度。"""

    class _MissingRun(_HostRepoFake):
        """模拟 Run 记录缺失的 Host 仓储替身。"""

        def get_run(self, conn, run_id, for_update=False):
            """返回 None，表示 Run 不存在。"""
            return None

    gateway = LiveHostGateway()
    store = _LiveStoreFake()
    store.research_host = _MissingRun()
    gateway._store = store
    with pytest.raises(ValueError, match="找不到"):
        gateway._job("run_x")
    no_job = _LiveStoreFake()
    no_job.job_repo = SimpleNamespace(get_job_by_id=lambda *args, **kwargs: None)
    gateway._store = no_job
    with pytest.raises(ValueError, match="后台 Job"):
        gateway._job("run_worker")


def test_live_gateway_observe_normalizes_real_read_paths():
    """live 网关把 Mission、Run、事件与交付账本归一化为可校验观测。"""
    gateway = LiveHostGateway()
    gateway._store = _LiveStoreFake(decision={"decision": "accept"})
    gateway._principal = SimpleNamespace(tenant_id="tenant_test", id="user_owner")
    observation = gateway._observe(
        {"message_id": "msg_1", "conversation_id": "conv_1"}, "run_worker"
    )
    assert observation["route_decision"] == "accept"
    assert observation["mission"] == {"mission_id": "mission_1", "status": "completed"}
    assert observation["run_phases"] == ["submitted", "running", "succeeded"]
    assert observation["delivery"] == {"status": "ready"}
    assert observation["acceptance"] == {"outcome": "pass"}
    assert observation["operations"] == [
        {"tool_name": "search_web"},
        {"tool_name": "search_1688"},
    ]
    result = _project_host_observation(CASE, observation, elapsed=1.0)
    assert result.mission_id == "mission_1"
    assert result.operation_count == 2
    assert result.token_usage["model_calls"] == 2


def test_live_gateway_observe_prefers_router_target_mission():
    """停止/追问路由记录的目标 Mission 优先于会话最新 Mission。"""
    gateway = LiveHostGateway()
    gateway._store = _LiveStoreFake(decision={"decision": "stop", "mission_id": "mission_old"})
    gateway._principal = SimpleNamespace(tenant_id="tenant_test", id="user_owner")
    observation = gateway._observe({"message_id": "msg_1", "conversation_id": "conv_1"}, None)
    assert observation["route_decision"] == "stop"
    assert observation["mission"] == {"mission_id": "mission_old", "status": "stopped"}
    assert observation["run"] is None and observation["run_phases"] is None


def test_live_gateway_loads_principal_from_configured_account(monkeypatch):
    """live 网关按配置租户与账号名加载正式主体，缺号时如实失败。"""
    calls: dict = {}

    class _AccountStore(_LiveStoreFake):
        """模拟可按账号解析正式主体的数据端口替身。"""

        class _Repo(_HostRepoFake):
            """模拟账号查询仓储替身。"""

            def active_user_id(self, conn, tenant_code, username):
                """记录账号查询参数并返回固定用户编号。"""
                calls["params"] = (tenant_code, username)
                return "user_owner"

        def __init__(self):
            """初始化带账号查询记录的端口替身。"""
            super().__init__()
            self.research_host = self._Repo()

    monkeypatch.setattr(
        "taozhi.config.load_config", lambda: SimpleNamespace(tenant_code="tenant_test")
    )
    gateway = LiveHostGateway()
    gateway._store = _AccountStore()
    assert gateway._load_principal() == {"principal_id": "user_owner"}
    assert calls["params"] == ("tenant_test", "owner")

    class _MissingAccount(_LiveStoreFake):
        """模拟配置账号不存在的端口替身。"""

        class _Repo(_HostRepoFake):
            """模拟账号缺失的仓储替身。"""

            def active_user_id(self, conn, tenant_code, username):
                """返回 None，表示配置账号不可用。"""
                return None

        def __init__(self):
            """初始化缺失账号的端口替身。"""
            super().__init__()
            self.research_host = self._Repo()

    missing = LiveHostGateway()
    missing._store = _MissingAccount()
    with pytest.raises(ValueError, match="评测账号"):
        missing._load_principal()


def test_live_gateway_account_defaults_and_override(monkeypatch):
    """真实网关默认使用正式账号 owner，并支持环境变量与显式覆盖。"""
    monkeypatch.delenv("ECOM_EVAL_HOST_USERNAME", raising=False)
    assert LiveHostGateway().username == "owner"
    monkeypatch.setenv("ECOM_EVAL_HOST_USERNAME", "staff")
    assert LiveHostGateway().username == "staff"
    assert LiveHostGateway(username="admin").username == "admin"


def test_harness_elapsed_is_measured_when_run_result_has_no_elapsed():
    """结果快照缺少耗时时使用挂架实测耗时，不补造模型侧耗时。"""
    raw = dict(RUN_RESULT)
    raw.pop("elapsed")
    started = time.perf_counter()
    result = HostEvalHarness(
        gateway=_FakeGateway(
            _observation(
                run={"run_id": "run_worker", "phase": "succeeded", "error": "", "result": raw}
            )
        )
    ).run(CASE)
    assert result.elapsed is not None and result.elapsed >= 0
    assert result.elapsed <= time.perf_counter() - started + 1.0
