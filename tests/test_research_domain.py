"""市场调研多智能体领域护栏、ToolOutcome、并行扇出与 ReAct 自纠错测试。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from research_support import prompt_text, scripted, tool_call

from taozhi.application.research.graph import (
    build_autonomous_agent_graph,
    execute_autonomous_agents,
)
from taozhi.application.research.hooks import RuntimeHooks, collect_new_steering
from taozhi.domain.errors import Denied
from taozhi.domain.research import (
    ResearchBudget,
    StopReason,
    SubagentTaskSpec,
    ToolCaller,
    authorize_subagent_tasks,
    classify_research_scope,
    classify_steering_impact,
    enforce_tool_allowed,
    evaluate_hard_stop,
)
from taozhi.infrastructure.tools.outcome import execute_tool_with_outcome

_LLM_DEFAULTS = {
    "base_url": "https://api.sensenova.cn/v1",
    "api_key": "test-key",
    "model": "sensenova-6.9-flash",
    "llm_max_tokens": 4096,
    "llm_timeout": 10,
    "llm_call_budget_seconds": 10,
    "sensenova_overseas_api_key": "",
    "sensenova_overseas_base_url": "",
}


def _llm_settings(**overrides):
    """构造 LLM 客户端测试所需的设置命名空间。

    Args:
        overrides: 覆盖默认字段的设置项。

    Returns:
        与 Settings 同形状的模型设置命名空间。
    """
    from types import SimpleNamespace

    return SimpleNamespace(**{**_LLM_DEFAULTS, **overrides})


def test_agent_catalog_uses_canonical_business_names():
    """规划、遥测与界面以同一角色编号查询名称。"""
    from taozhi.domain.agent_catalog import agent_display_name

    assert agent_display_name("rag.planner") == "查询规划器"
    assert agent_display_name("rag.generator") == "知识问答生成器"
    assert agent_display_name("bi.semantic_layer") == "指标语义层（受控 SQL）"
    assert agent_display_name("research.sourcing") == "1688 采购分析师"
    assert agent_display_name("1688源头工厂采购专员") == "1688源头工厂采购专员"


def test_research_scope_and_task_tool_guard():
    """纯全网口碑调研封禁 1688/Amazon；且子智能体不得调用未被授权的工具。"""
    scope_web_only = classify_research_scope(
        "检索全网关于【骨传导运动耳机】的最新行业趋势与买家差评"
    )
    assert not scope_web_only.needs_sourcing
    assert "search_1688" in scope_web_only.forbidden_tools
    assert "search_amazon" in scope_web_only.forbidden_tools

    enforce_tool_allowed("search_web", scope_web_only, caller=ToolCaller.RESEARCH_WORKER)
    with pytest.raises(Denied) as exc_scope:
        enforce_tool_allowed("search_1688", scope_web_only, caller=ToolCaller.RESEARCH_WORKER)
    assert exc_scope.value.status == 403
    assert exc_scope.value.code == "TOOL_OUT_OF_SCOPE"

    scope_sourcing = classify_research_scope("对比【磁吸手机壳】1688 出厂底价与亚马逊售价")
    with pytest.raises(Denied) as exc_role:
        enforce_tool_allowed("search_amazon", scope_sourcing, caller=ToolCaller.SYNTHESIZER)
    assert exc_role.value.status == 403
    assert exc_role.value.code == "TOOL_NOT_GRANTED"


def test_authorize_subagent_tasks_prunes_and_caps():
    """领域守卫必须裁掉越权任务与工具，并严格限制单轮并行数。"""
    scope_web_only = classify_research_scope("分析【智能保温杯】全网消费者痛点")
    budget = ResearchBudget(
        max_turns=5, max_parallel_subagents=2, max_subagent_steps=3, timeout_seconds=180.0
    )

    proposed = [
        SubagentTaskSpec(
            "t1",
            "全网口碑员",
            "查口碑",
            ("search_web", "search_1688", "get_current_time"),
            ("智能保温杯",),
        ),
        SubagentTaskSpec(
            "t2",
            "越权采购员",
            "查1688底价",
            ("search_1688", "search_amazon", "get_current_time"),
            ("智能保温杯",),
        ),
        SubagentTaskSpec(
            "t3", "网页深抓员", "深抓评测", ("fetch_web_page",), ("https://example.com",)
        ),
        SubagentTaskSpec("t4", "超额任务", "超出并发上限", ("search_web",), ("保温杯",)),
    ]

    plan = authorize_subagent_tasks(proposed, scope=scope_web_only, budget=budget)
    assert len(plan.tasks) == 2
    assert plan.tasks[0].suggested_tools == ("search_web", "get_current_time")
    assert plan.tasks[1].task_id == "t2"
    assert plan.tasks[1].suggested_tools == ("get_current_time",)
    assert any("建议工具越界" in msg for msg in plan.guard_rejections)
    assert any("超出单轮并发上限" in msg for msg in plan.guard_rejections)


def test_hard_stop_priorities():
    """校验硬停止优先级：CANCELLED > COMPLETED > TIMEOUT > MAX_TURNS > CONTINUE。"""
    budget = ResearchBudget(
        max_turns=5, max_parallel_subagents=4, max_subagent_steps=3, timeout_seconds=120.0
    )

    d_cancel = evaluate_hard_stop(
        turn=1,
        elapsed_seconds=1.0,
        cancelled=True,
        has_report=False,
        evidence_count=2,
        budget=budget,
    )
    assert d_cancel.should_stop and not d_cancel.force_synthesize
    assert d_cancel.stop_reason == StopReason.CANCELLED

    d_done = evaluate_hard_stop(
        turn=2,
        elapsed_seconds=10.0,
        cancelled=False,
        has_report=True,
        evidence_count=2,
        budget=budget,
    )
    assert d_done.should_stop and d_done.stop_reason == StopReason.COMPLETED

    d_timeout_salvage = evaluate_hard_stop(
        turn=2,
        elapsed_seconds=125.0,
        cancelled=False,
        has_report=False,
        evidence_count=2,
        budget=budget,
    )
    assert d_timeout_salvage.should_stop and d_timeout_salvage.force_synthesize
    assert d_timeout_salvage.stop_reason == StopReason.TIMEOUT

    d_timeout_empty = evaluate_hard_stop(
        turn=2,
        elapsed_seconds=125.0,
        cancelled=False,
        has_report=False,
        evidence_count=0,
        budget=budget,
    )
    assert d_timeout_empty.should_stop and not d_timeout_empty.force_synthesize

    d_max_turns = evaluate_hard_stop(
        turn=6,
        elapsed_seconds=20.0,
        cancelled=False,
        has_report=False,
        evidence_count=1,
        budget=budget,
    )
    assert d_max_turns.should_stop and d_max_turns.force_synthesize
    assert d_max_turns.stop_reason == StopReason.MAX_TURNS

    d_cont = evaluate_hard_stop(
        turn=2,
        elapsed_seconds=20.0,
        cancelled=False,
        has_report=False,
        evidence_count=1,
        budget=budget,
    )
    assert not d_cont.should_stop and d_cont.stop_reason == StopReason.CONTINUE


def test_tool_outcome_distinguishes_empty_error_timeout_cancel():
    """工具结构化回执必须显式区分 empty / error / timeout / cancelled。"""
    assert (
        execute_tool_with_outcome("search_web", lambda query: [], {"query": "x"}).status == "empty"
    )

    def boom(**_):
        """模拟上游返回 502 的失败调用。

        Args:
            _: 被忽略的位置参数。
        """
        raise RuntimeError("upstream 502")

    err = execute_tool_with_outcome("search_web", boom, {"query": "x"})
    assert err.status == "error"
    assert err.dispatched is True
    assert "upstream 502" in err.error_reason

    def slow(**_):
        """模拟慢调用，休眠后返回空结果。

        Args:
            _: 被忽略的位置参数。
        """
        time.sleep(1.5)
        return []

    to = execute_tool_with_outcome("search_web", slow, {"query": "x"}, remaining_seconds=0.5)
    assert to.status == "timeout"
    assert to.dispatched is True

    ev = threading.Event()
    ev.set()
    ca = execute_tool_with_outcome(
        "search_web", lambda query: [{"title": "a"}], {"query": "x"}, cancel_event=ev
    )
    assert ca.status == "cancelled"
    assert ca.dispatched is False
    exhausted = execute_tool_with_outcome("search_web", boom, {}, remaining_seconds=0)
    assert exhausted.status == "timeout" and exhausted.dispatched is False


def test_tool_timeout_in_queue_is_not_dispatched():
    """验证排队超时的工具被取消且未实际派发。"""
    queued = Future()
    tool = MagicMock()
    with patch("taozhi.infrastructure.tools.outcome._get_tool_pool") as pool:
        pool.return_value.submit.return_value = queued
        result = execute_tool_with_outcome("search_web", tool, {}, remaining_seconds=0.5)
    assert queued.cancelled() and result.status == "timeout" and result.dispatched is False
    tool.assert_not_called()


def test_steering_impact_classification():
    """验证运行期动态干预影响维度识别。"""
    imp_sourcing = classify_steering_impact("优先对比义乌 1688 源头工厂出厂报价")
    assert imp_sourcing.invalidate_wholesale and not imp_sourcing.invalidate_web

    imp_web = classify_steering_impact("重点补充全网消费者差评和痛点评价")
    assert imp_web.invalidate_web


def test_parallel_orchestrator_and_react_query_refinement(research_llm):
    """测试真多智能体并行调度 + 子智能体空结果自主换词重查 + 单调进度推进。"""
    events = []

    def emit(stage: str, pct: int):
        """记录研究阶段进度事件。"""
        events.append((stage, pct))

    web_queries_seen = []

    def fake_search_web(query: str, limit: int = 15, timeout: float = 12.0):
        """替身网页检索：首轮返回空、次轮返回结果。"""
        web_queries_seen.append(query)
        if len(web_queries_seen) == 1:
            return []
        return [{"title": "便携充气泵实测", "snippet": "散热噪音是主要差评点，主流零售 129 元"}]

    lock = threading.Lock()
    counters = {"web": 0, "sourcing": 0}

    def subagent_script(context, index):
        """按角色编排两路子智能体的原生工具调用。"""
        del index
        if "市场情报" in prompt_text(context):
            with lock:
                counters["web"] += 1
                step = counters["web"]
            if step == 1:
                return tool_call("search_web", query="便携充气泵 极致窄词")
            if step == 2:
                return tool_call("search_web", query="便携充气泵 差评")
            return tool_call(
                "submit_findings",
                findings_summary="消费者高频痛点为散热噪音，主流零售价约 129 元。",
                key_metrics=["零售价约129元"],
            )
        with lock:
            counters["sourcing"] += 1
            step = counters["sourcing"]
        if step == 1:
            return tool_call("search_1688", query="便携充气泵")
        return tool_call(
            "submit_findings",
            findings_summary="1688源头工厂出厂价 38 元，起订量 50 个。",
            key_metrics=["1688出厂价38元", "MOQ 50个"],
        )

    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 便携充气泵市场调研报告\n\n## 1. 市场需求与痛点\n散热噪音突出，零售 129 元；1688 出厂 38 元。"
    scripted(
        mock_llm,
        lead=[
            tool_call(
                "spawn_subagent",
                reason="同时启动全网差评深挖与1688出厂价核查两路并行调查",
                outline=["市场需求与痛点", "供应链成本结构", "选品策略"],
                subtasks=[
                    {
                        "role": "research.market_intelligence",
                        "goal": "查明便携充气泵消费者痛点与零售定价",
                        "suggested_tools": ["search_web", "fetch_web_page"],
                        "seed_queries": ["便携充气泵 极致窄词 差评"],
                        "channel_hint": "web",
                    },
                    {
                        "role": "research.sourcing",
                        "goal": "核查1688便携充气泵出厂底价与MOQ",
                        "suggested_tools": ["search_1688"],
                        "seed_queries": ["便携充气泵"],
                        "channel_hint": "sourcing",
                    },
                ],
            ),
            tool_call(
                "finalize_report",
                reason="双路证据包均已齐备且数据有效，移交合成研报",
                outline=["市场需求与痛点", "供应链成本结构", "选品策略"],
            ),
        ],
        subagent=subagent_script,
    )

    with research_llm(mock_llm):
        with patch(
            "taozhi.infrastructure.tools.search_web.search_web", side_effect=fake_search_web
        ):
            with patch(
                "taozhi.infrastructure.tools.search_1688.search_1688",
                return_value=[{"title": "东莞充气泵源头厂", "price": 38}],
            ):
                res = execute_autonomous_agents(
                    keyword="便携充气泵",
                    user_query="调研便携充气泵全网差评与1688出厂价",
                    emit_event_fn=emit,
                )

    assert res["system_status"] == "COMPLETED"
    assert len(web_queries_seen) == 2
    assert len(res["evidence_pool"]) == 2
    assert len(res["platforms"]) == 2
    pcts = [pct for _, pct in events]
    assert pcts == sorted(pcts)
    assert pcts[-1] == 100


@pytest.mark.parametrize("timezone,with_search", [("UTC", False), (None, True)])
def test_clock_reading_reaches_report_without_creating_market_data(
    timezone, with_search, research_llm
):
    """时间出现在工具轨迹与报告中，空的商品检索仍保留空结果。"""
    goal = "核对当前时间并检索商品" if with_search else "查询 UTC 当前时间"
    allowed_tools = ["get_current_time", "search_web"] if with_search else ["get_current_time"]
    subagent_script = [
        tool_call("get_current_time", **({"timezone": timezone} if timezone else {})),
    ]
    if with_search:
        subagent_script.append(tool_call("search_web", query="耳机"))
    subagent_script.append(tool_call("submit_findings", findings_summary="工具执行完毕"))
    llm = MagicMock()
    llm.chat.side_effect = RuntimeError("触发基于观测的报告")
    scripted(
        llm,
        lead=[
            tool_call(
                "spawn_subagent",
                reason=goal,
                subtasks=[
                    {
                        "role": "research.generalist",
                        "goal": goal,
                        "suggested_tools": allowed_tools,
                    }
                ],
            ),
            tool_call("finalize_report", reason="回答用户"),
        ],
        subagent=subagent_script,
    )
    with (
        research_llm(llm),
        patch("taozhi.infrastructure.tools.search_web.search_web", return_value=[]) as search,
    ):
        result = execute_autonomous_agents(keyword="耳机", user_query=goal)

    (evidence,) = result["evidence_pool"]
    (reading,) = evidence["time_references"]
    stamp, zone = reading.removesuffix(")").split(" (")
    assert datetime.fromisoformat(stamp).utcoffset() is not None
    assert zone == (timezone or "Asia/Shanghai")
    assert reading in llm.chat.call_args.args[0]
    assert reading in result["report"]
    assert evidence["platform_items"] == {}
    (worker,) = [tr for tr in result["audit_trail"] if tr["role"] == "research.generalist"]
    first = worker["tools"][0]
    assert first["tool_name"] == "get_current_time"
    assert first["dispatched"] and first["status"] == "ok" and first["result_summary"] == reading
    assert first["parameters"] == ({"timezone": timezone} if timezone else {})
    assert worker["scratch_files"] == []
    if with_search:
        search.assert_called_once()
        assert evidence["status"] == "empty"
        assert result["platforms"][0]["items_count"] == 0
    else:
        search.assert_not_called()
        assert evidence["status"] == "ok" and evidence["channel"] == "clock"
        assert result["platforms"] == []


def test_live_cancel_and_mid_flight_steering(research_llm):
    """测试运行中取消熔断，以及中途动态 Steering 回调驱动主脑增量补采。"""
    mock_llm_cancel = MagicMock()
    mock_llm_cancel.chat.return_value = ""
    scripted(
        mock_llm_cancel,
        lead=[
            tool_call(
                "spawn_subagent",
                reason="首轮调研",
                subtasks=[
                    {
                        "role": "research.market_intelligence",
                        "goal": "查趋势",
                        "suggested_tools": ["search_web"],
                        "seed_queries": ["无线耳机"],
                    }
                ],
            )
        ],
        subagent=[
            tool_call("search_web", query="无线耳机"),
            tool_call("submit_findings", findings_summary="全网销量高。"),
        ],
    )
    cancel_checks = iter([False, True])
    with research_llm(mock_llm_cancel):
        with patch(
            "taozhi.infrastructure.tools.search_web.search_web",
            return_value=[{"title": "耳机", "snippet": "热销"}],
        ):
            res_cancel = execute_autonomous_agents(
                keyword="无线耳机",
                check_cancel_fn=lambda: next(cancel_checks, True),
            )
    assert res_cancel["cancelled"] is True
    assert res_cancel["stop_reason"] == StopReason.CANCELLED.value
    assert res_cancel["report"] == ""

    steer_calls = {"n": 0}

    def fetch_steering():
        """依次返回空与补充核查指令，模拟用户中途干预。"""
        steer_calls["n"] += 1
        return [] if steer_calls["n"] == 1 else ["补充核查 1688 源头工厂出厂价"]

    events = []
    mock_llm_steer = MagicMock()
    mock_llm_steer.chat.return_value = "# 无线鼠标研报\n已按动态干预补充核查 1688 出厂底价 18 元。"

    def lead_script(context, index):
        """按提示词中的干预与角色线索选择 Lead 原生工具调用。"""
        del index
        text = prompt_text(context)
        if "补充核查 1688" not in text:
            return tool_call(
                "spawn_subagent",
                reason="先查全网口碑",
                subtasks=[
                    {
                        "role": "research.market_intelligence",
                        "goal": "查口碑",
                        "suggested_tools": ["search_web"],
                        "seed_queries": ["无线鼠标"],
                    }
                ],
            )
        if "1688 采购分析师" not in text:
            return tool_call(
                "spawn_subagent",
                reason="收到用户中途干预，增派1688采购专员核查出厂底价",
                subtasks=[
                    {
                        "role": "research.sourcing",
                        "goal": "查1688底价",
                        "suggested_tools": ["search_1688"],
                        "seed_queries": ["无线鼠标"],
                    }
                ],
            )
        return tool_call("finalize_report", reason="证据与干预均已落地，合成研报")

    def subagent_script(context, index):
        """1688 采购专员直接交卷；全网专员直接交卷。"""
        del index
        text = prompt_text(context)
        if "1688" in text and "采购" in text:
            return tool_call("submit_findings", findings_summary="1688出厂价18元。")
        return tool_call("submit_findings", findings_summary="全网口碑良好。")

    scripted(mock_llm_steer, lead=lead_script, subagent=subagent_script)

    with research_llm(mock_llm_steer):
        res_steer = execute_autonomous_agents(
            keyword="无线鼠标",
            emit_event_fn=lambda s, p: events.append((s, p)),
            fetch_steering_fn=fetch_steering,
        )

    assert res_steer["cancelled"] is False
    assert res_steer["system_status"] == "COMPLETED"
    assert any(s.startswith("[steering]") for s, _ in events)
    roles = [s["role"] for s in res_steer["subagents"]]
    assert "research.sourcing" in roles


def test_checkpointer_required_for_persistent_graph():
    """测试启用持久化/中断约束时，未传 checkpointer 必须立即快速失败。"""
    with pytest.raises(ValueError, match="checkpointer"):
        build_autonomous_agent_graph(checkpointer=None, require_checkpointer=True)
    with pytest.raises(ValueError, match="checkpointer"):
        execute_autonomous_agents(keyword="无线耳机", require_checkpointer=True)


def test_idempotent_steering_deduplicates_by_event_id():
    """测试带唯一 id 的 Steering 队列在跨通道重放/重试下严格幂等。"""
    hooks = RuntimeHooks(
        fetch_steering_fn=lambda: [
            {"id": "req_1", "text": "核查1688底价"},
            {"id": "req_1", "text": "核查1688底价"},
            {"id": "req_2", "text": "核查1688底价"},
        ]
    )
    state = {
        "steering_inbox": ["初始指令"],
        "steering_event_ids": ["req_0"],
    }
    delta_texts, delta_ids, all_inbox = collect_new_steering(state, hooks)
    assert delta_ids == ["req_1", "req_2"]
    assert delta_texts == ["核查1688底价", "核查1688底价"]
    assert all_inbox == ["初始指令", "核查1688底价", "核查1688底价"]

    state["steering_inbox"].extend(delta_texts)
    state["steering_event_ids"].extend(delta_ids)
    delta_texts_2, delta_ids_2, _ = collect_new_steering(state, hooks)
    assert delta_texts_2 == []
    assert delta_ids_2 == []


def test_wall_clock_started_at_triggers_timeout_across_processes():
    """测试基于 Wall-Clock time.time() 的全局超期检测（不依赖进程局部 perf_counter）。"""
    state = {
        "keyword": "蓝牙耳机",
        "user_query": "调研蓝牙耳机",
        "turn_count": 0,
        "max_turns": 5,
        "timeout_seconds": 60.0,
        "started_at": time.time() - 120.0,
        "evidence_pool": [],
        "steering_inbox": [],
        "steering_event_ids": [],
        "long_term_memory": [],
        "working_memory": {},
        "compactions": [],
        "context_stats": {},
    }
    from taozhi.application.research.lead_agent import lead_agent_node

    out = lead_agent_node(state)
    assert out["stop_reason"] == StopReason.TIMEOUT.value
    assert out["system_status"] == "TIMEOUT"


def test_expire_stale_reviews_cancels_expired_rows():
    """测试 Worker 扫表能自动清理超过 review_timeout 的滞留待审任务并写审计事件。"""
    from taozhi.infrastructure.persistence.job_repo import expire_stale_reviews

    fake_conn = MagicMock()
    stale_rows = [{"id": "job_stale_1", "tenant_id": "mofa", "run_version": 2}]
    with patch("taozhi.infrastructure.persistence.job_repo.fetch_all", return_value=stale_rows):
        count = expire_stale_reviews(conn=fake_conn)
    assert count == 1
    fake_conn.execute.assert_called_once()
    args = fake_conn.execute.call_args[0]
    assert "INSERT INTO task_events" in args[0]
    assert args[1] == ("mofa", "job_stale_1", 2)


def test_research_host_worker_reads_budgets_from_settings():
    """测试 Host Worker 从 get_settings() 读取 llm_timeout 与调研预算（等价覆盖已删除的旧执行入口）。"""
    from types import SimpleNamespace

    from taozhi.application.research.host import worker as host_worker
    from taozhi.domain.research_host import MissionPolicy

    fake_settings = SimpleNamespace(
        llm_timeout=95,
        research_max_turns=4,
        research_max_parallel_subagents=2,
        research_max_subagent_steps=3,
        memory_recall_enabled=True,
    )
    mission = {
        "id": "mission_1",
        "tenant_id": "mofa",
        "title": "蓝牙耳机",
        "original_request": "分析蓝牙耳机市场",
        "conversation_id": "conversation_1",
        "status": "active",
        "policy": MissionPolicy().to_dict(),
        "authorization_refs": {},
    }
    job = {"id": "job_res_1", "tenant_id": "mofa", "run_version": 1}
    payload = {"run_id": "run_1", "thread_id": "wthread_1", "mission_id": "mission_1"}
    store = MagicMock()
    store.research_host.get_run.return_value = {"id": "run_1", "phase": "submitted"}
    store.research_host.get_mission.return_value = mission
    store.research_host.latest_delivery.return_value = None
    store.research_host.claim_inbox.return_value = []
    captured = {}

    def _fake_execute(**kwargs):
        """替身调研执行入口，记录预算参数后主动中止，避免依赖真实图执行。

        Args:
            kwargs: 关键字参数。
        """
        captured.update(kwargs)
        raise RuntimeError("捕获预算参数后中止")

    with (
        patch("taozhi.application.research.host.worker.get_settings", return_value=fake_settings),
        patch(
            "taozhi.application.research.host.worker.execute_autonomous_agents",
            side_effect=_fake_execute,
        ),
        pytest.raises(RuntimeError),
    ):
        host_worker.run_worker_run(store, job, payload)

    assert captured["timeout_seconds"] == 240.0
    assert captured["max_turns"] == 4
    assert captured["max_parallel_subagents"] == 2
    assert captured["max_subagent_steps"] == 3
    assert captured["require_checkpointer"] is True
    assert captured["conversation_id"] == "conversation_1"
    assert captured["keyword"] == "蓝牙耳机"
    assert captured["initial_steering"] == []


def test_checkpoint_cross_version_resume_hydrates_evidence(research_llm):
    """测试任务失败后跨 run_version 重试能从 LangGraph 检查点恢复证据，实现断点续跑。"""
    from langgraph.checkpoint.memory import MemorySaver

    saver = MemorySaver()
    mock_llm_v1 = MagicMock()
    mock_llm_v1.chat.return_value = "# V1 调研报告"
    scripted(
        mock_llm_v1,
        lead=[
            tool_call(
                "spawn_subagent",
                reason="首轮派遣全网研究专员",
                outline=["市场格局"],
                subtasks=[
                    {
                        "role": "research.market_intelligence",
                        "goal": "检索消费者核心评价",
                        "suggested_tools": ["search_web"],
                        "seed_queries": ["无线充电器"],
                    }
                ],
            ),
            tool_call(
                "finalize_report", reason="证据充分，直接生成报告", outline=["市场格局", "竞品建议"]
            ),
        ],
        subagent=[
            tool_call("search_web", query="无线充电器"),
            tool_call("submit_findings", findings_summary="磁吸快充散热需求高。"),
        ],
    )

    with research_llm(mock_llm_v1):
        with patch(
            "taozhi.infrastructure.tools.search_web.search_web",
            return_value=[{"title": "测评", "snippet": "散热好"}],
        ):
            res_v1 = execute_autonomous_agents(
                keyword="无线充电器",
                job_id="job_ckpt_resume_1",
                run_version=1,
                checkpointer=saver,
                require_checkpointer=True,
            )
    assert len(res_v1["evidence_pool"]) == 1

    resume_events = []
    mock_llm_v2 = MagicMock()
    mock_llm_v2.chat.return_value = "# V2 断点续跑报告\n已复用 V1 采集的磁吸快充实证。"
    scripted(
        mock_llm_v2,
        lead=[
            tool_call(
                "finalize_report",
                reason="从检查点继承既有证据，直接合成本轮终审研报",
                outline=["市场格局", "断点续跑汇总"],
            )
        ],
    )

    with research_llm(mock_llm_v2):
        res_v2 = execute_autonomous_agents(
            keyword="无线充电器",
            job_id="job_ckpt_resume_1",
            run_version=2,
            checkpointer=saver,
            require_checkpointer=True,
            emit_event_fn=lambda s, p: resume_events.append((s, p)),
        )

    assert any(s.startswith("[system]") and "检查点恢复" in s for s, _ in resume_events)
    assert len(res_v2["evidence_pool"]) >= 1
    assert "V2 断点续跑报告" in res_v2["report"]


def test_research_host_worker_emits_working_memory_event():
    """Host Worker 把 Lead 的工作记忆快照写入线程事件流。"""
    from types import SimpleNamespace

    from taozhi.application.research.host import worker as host_worker
    from taozhi.domain.research_host import MissionPolicy

    fake_settings = SimpleNamespace(
        llm_timeout=95,
        research_max_turns=4,
        research_max_parallel_subagents=2,
        research_max_subagent_steps=3,
        memory_recall_enabled=True,
    )
    mission = {
        "id": "mission_wm",
        "tenant_id": "mofa",
        "title": "蓝牙耳机",
        "original_request": "分析蓝牙耳机市场",
        "conversation_id": "conversation_wm",
        "status": "active",
        "policy": MissionPolicy().to_dict(),
        "authorization_refs": {},
    }
    job = {"id": "job_wm", "tenant_id": "mofa", "run_version": 1}
    payload = {"run_id": "run_wm", "thread_id": "wthread_wm", "mission_id": "mission_wm"}
    store = MagicMock()
    store.research_host.get_run.return_value = {"id": "run_wm", "phase": "submitted"}
    store.research_host.get_mission.return_value = mission
    store.research_host.latest_delivery.return_value = None
    store.research_host.claim_inbox.return_value = []
    store.connection.return_value.__enter__.return_value = object()
    captured = {}

    def _fake_execute(**kwargs):
        """记录执行参数并触发工作记忆回调后中止。

        Args:
            kwargs: 关键字参数。
        """
        captured.update(kwargs)
        kwargs["working_memory_fn"](
            {
                "goal": "蓝牙耳机",
                "steps": [{"id": 1, "title": "采集定价", "status": "in_progress", "notes": ""}],
            }
        )
        raise RuntimeError("捕获回调后中止")

    with (
        patch("taozhi.application.research.host.worker.get_settings", return_value=fake_settings),
        patch(
            "taozhi.application.research.host.worker.execute_autonomous_agents",
            side_effect=_fake_execute,
        ),
        pytest.raises(RuntimeError),
    ):
        host_worker.run_worker_run(store, job, payload)
    events = [
        call.kwargs
        for call in store.research_host.append_event.call_args_list
        if call.kwargs.get("event_type") == "working_memory"
    ]
    assert events and events[0]["payload"]["goal"] == "蓝牙耳机"


def test_classify_research_scope_uses_least_privilege_for_doc_queries():
    """纯知识库检索仅授予 search_documents，明确要求整章精读时才授予 read_document_section。"""
    narrow = classify_research_scope(
        "只使用企业知识库的 GOV-006 图01读数 作为检索词。复核《文档与知识库管理制度》图01。"
    )
    assert narrow.allowed_tools == ("search_documents",)
    assert "read_document_section" in narrow.forbidden_tools
    assert "get_current_time" in narrow.forbidden_tools

    deep = classify_research_scope("只检索企业文档《售后手册》，请连续精读第三章完整正文。")
    assert "search_documents" in deep.allowed_tools
    assert "read_document_section" in deep.allowed_tools


def test_source_tools_include_document_and_internal_data_and_unwrap_excerpts():
    """文档与内部经营工具应归属 SOURCE_TOOLS，且摘录应合并句内硬换行。"""
    from taozhi.domain.research import (
        ALL_RESEARCH_TOOLS,
        SOURCE_TOOLS,
        UTILITY_TOOLS,
        report_document_excerpts,
    )

    assert "search_documents" in SOURCE_TOOLS
    assert "read_document_section" in SOURCE_TOOLS
    assert "query_business_metrics" in SOURCE_TOOLS
    assert "query_internal_inventory" in SOURCE_TOOLS
    assert set(ALL_RESEARCH_TOOLS) == set(SOURCE_TOOLS) | set(UTILITY_TOOLS)

    excerpts = report_document_excerpts(
        {
            "status": "ok",
            "platform_items": {
                "web": [
                    {
                        "source": "local-document",
                        "level": 2,
                        "doc_id": "DOC_037",
                        "snippet": "处理要求是把接口外形与数据规范分开记录，\n\n核对线材条件。",
                    }
                ]
            },
        }
    )
    assert excerpts == [
        {
            "doc_id": "DOC_037",
            "snippet": "处理要求是把接口外形与数据规范分开记录，核对线材条件。",
        }
    ]
