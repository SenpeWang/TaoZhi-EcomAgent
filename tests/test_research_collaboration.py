"""多智能体协同总线、AgentHarness 循环韧性与调研 Host 安全性单元测试。"""

from __future__ import annotations

import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from taozhi.application.agent.contracts import AgentStop, AgentTool
from taozhi.application.agent.loop import Agent
from taozhi.application.research.collaboration import LinkedCancelEvent, MissionBus
from taozhi.application.research.host import checks, service as host_service
from taozhi.application.research.lead_agent import _LeadLoop
from taozhi.domain.ai.types import Model, StreamEvent, Tool, ToolCall
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied
from taozhi.domain.research_host import CheckOutcome, CheckType
from taozhi.infrastructure.persistence.research_task_repo import create_tasks


def _model() -> Model:
    """构造测试模型。"""
    return Model(
        id="m",
        name="m",
        provider="fake",
        api="fake",
        base_url="",
        context_window=8192,
        max_tokens=512,
    )


def test_mission_bus_mailbox_shared_artifacts_and_linked_cancel(tmp_path: Path) -> None:
    """MissionBus 支持定向/广播邮箱、共享工作区工件、peer_digest 与复合取消传播。"""
    bus = MissionBus(mission_id="m_coop", root_dir=tmp_path)
    bus.write_shared_artifact("price_table.json", '{"min": 19}')
    bus.post(
        sender="t_sourcing",
        recipient="t_market",
        kind="finding",
        topic="出厂价",
        summary="1688 最小起订 50 个，单价 19 元",
        artifact_path="price_table.json",
    )
    bus.post(
        sender="t_market", recipient="*", kind="note", topic="卖点", summary="消费者关注防摔与散热"
    )

    inbox = bus.read_inbox("t_market")
    assert len(inbox) == 1 and inbox[0].topic == "出厂价"
    digest = bus.peer_digest(exclude_sender="t_sourcing")
    assert "防摔与散热" in digest and "19 元" not in digest

    mission_evt = threading.Event()
    linked = LinkedCancelEvent(subagent_event=threading.Event(), mission_event=mission_evt)
    assert linked.is_set() is False
    mission_evt.set()
    assert linked.is_set() is True

    base_dir = bus.workspace.base_dir
    assert (base_dir / "artifacts" / "price_table.json").is_file()
    bus.close()
    assert not base_dir.exists()


def test_agent_loop_malformed_json_self_correction_and_doom_loop() -> None:
    """畸形 JSON 参数回传 is_error 引导自纠；连续 3 次同参调用触发 LOOP_DETECTED 熔断。"""
    turns = {"n": 0}

    def self_correct_stream(model, context):
        """首轮发畸形 JSON 哨兵，次轮自纠收敛。"""
        del model
        turns["n"] += 1
        if turns["n"] == 1:
            yield StreamEvent(
                type="tool_call",
                tool_call=ToolCall(
                    id="c1",
                    name="search",
                    arguments={"__malformed_json__": "{q", "__parse_error__": "EOF"},
                ),
            )
        else:
            assert any(getattr(m, "is_error", False) for m in context.messages)
            yield StreamEvent(type="text_delta", delta="自纠完成")
        yield StreamEvent(type="done")

    search_tool = AgentTool(
        spec=Tool(name="search", description="s", parameters={}),
        execute=lambda a: "ok",
        read_only=True,
    )
    agent = Agent(model=_model(), stream_fn=self_correct_stream, tools=(search_tool,), max_turns=4)
    res = agent.prompt("go")
    assert res.stop is AgentStop.STOP and res.content == "自纠完成"

    def loop_stream(model, context):
        """每轮重复完全相同的工具参数触发死循环检测。"""
        del model, context
        yield StreamEvent(
            type="tool_call",
            tool_call=ToolCall(id="c_loop", name="search", arguments={"q": "same"}),
        )
        yield StreamEvent(type="done")

    doom_agent = Agent(model=_model(), stream_fn=loop_stream, tools=(search_tool,), max_turns=6)
    doom_res = doom_agent.prompt("loop")
    assert doom_res.stop is AgentStop.LOOP_DETECTED
    assert doom_res.turns == 3


def test_agent_parallel_readonly_tools_preserve_order_and_terminal_short_circuits() -> None:
    """只读并行工具批次按原请求顺序回传结果，非只读或终止工具按序执行并立即短路。"""

    def slow_first(args):
        """模拟首条慢速只读工具调用。"""
        time.sleep(0.05)
        return f"first:{args['n']}"

    def fast_second(args):
        """模拟次条快速只读工具调用。"""
        return f"second:{args['n']}"

    ro_tools = (
        AgentTool(
            spec=Tool(name="t1", description="", parameters={}), execute=slow_first, read_only=True
        ),
        AgentTool(
            spec=Tool(name="t2", description="", parameters={}), execute=fast_second, read_only=True
        ),
    )
    seq = iter(
        [
            [
                StreamEvent(
                    type="tool_call", tool_call=ToolCall(id="c1", name="t1", arguments={"n": 1})
                ),
                StreamEvent(
                    type="tool_call", tool_call=ToolCall(id="c2", name="t2", arguments={"n": 2})
                ),
                StreamEvent(type="done"),
            ],
            [StreamEvent(type="text_delta", delta="done"), StreamEvent(type="done")],
        ]
    )
    ro_agent = Agent(model=_model(), stream_fn=lambda m, c: iter(next(seq)), tools=ro_tools)
    ro_res = ro_agent.prompt("parallel")
    tool_msgs = [m for m in ro_res.messages if getattr(m, "tool_call_id", "")]
    assert [m.content for m in tool_msgs] == ["first:1", "second:2"]

    called = []
    term_tools = (
        AgentTool(
            spec=Tool(name="fin", description="", parameters={}),
            execute=lambda a: called.append("fin") or "ok",
            terminal=True,
        ),
        AgentTool(
            spec=Tool(name="after", description="", parameters={}),
            execute=lambda a: called.append("after") or "never",
        ),
    )
    term_agent = Agent(
        model=_model(),
        stream_fn=lambda m, c: iter(
            [
                StreamEvent(
                    type="tool_call", tool_call=ToolCall(id="x1", name="fin", arguments={})
                ),
                StreamEvent(
                    type="tool_call", tool_call=ToolCall(id="x2", name="after", arguments={})
                ),
                StreamEvent(type="done"),
            ]
        ),
        tools=term_tools,
    )
    term_res = term_agent.prompt("stop early")
    assert term_res.stop is AgentStop.TERMINAL
    assert called == ["fin"]


def test_host_checks_exempt_synthesizer_accept_doc_refs_and_fail_closed(monkeypatch) -> None:
    """Host 自检跳过 synthesizer 工具要求，识别 DOC_ 引用，数字核验异常时安全未知。"""
    from taozhi.application.research.host import checks as host_checks

    report = "# 结论\n\n## 依据\n按文档《售后规定》[DOC_001] 记载，执行标准清晰且超过200字。" + (
        "补充合规说明。" * 20
    )
    evidence = [
        {
            "status": "ok",
            "channel": "web",
            "summary": "DOC_001 原文规定明确。",
            "key_metrics": [],
            "gaps_or_errors": [],
        }
    ]
    result = {
        "subagents": [
            {
                "agent_type": "subagent",
                "role": "research.market_intelligence",
                "tools": [{"name": "search_documents"}],
            },
            {"agent_type": "synthesizer", "role": "research.synthesizer", "tools": []},
        ]
    }
    monkeypatch.setattr(
        host_checks,
        "numbers_supported",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    out = {c.check_type: c.outcome for c in checks.run_self_checks(report, result, evidence)}
    assert out[CheckType.CITATION_GROUNDED.value] is CheckOutcome.PASS
    assert out[CheckType.TOOL_TRACE_COMPLETE.value] is CheckOutcome.PASS
    assert out[CheckType.NUMBERS_SUPPORTED.value] is CheckOutcome.UNKNOWN


def test_subagent_task_pks_unique_sse_idor_blocked_and_lead_finish_delta_only() -> None:
    """子任务主键全局唯一；非线程属主禁止读取 SSE；_LeadLoop.finish 仅返回新增列表增量。"""
    captured_ids = []

    class _FakeConn:
        """用于采集生成子任务主键的假数据库连接。"""

        def execute(self, sql, params=()):
            """记录 SQL 执行参数。"""
            captured_ids.append(params[0])
            row = {"id": params[0], "task_key": params[4]}
            return SimpleNamespace(fetchone=lambda: row)

    create_tasks(
        _FakeConn(), tenant_id="t1", job_id="job_1", run_version=1, briefs=[{"task_id": "sub_1"}]
    )
    create_tasks(
        _FakeConn(), tenant_id="t1", job_id="job_2", run_version=1, briefs=[{"task_id": "sub_1"}]
    )
    assert len(set(captured_ids)) == 2 and all(pk != "sub_1" for pk in captured_ids)

    fake_store = SimpleNamespace(
        connection=nullcontext,
        research_host=SimpleNamespace(
            get_thread=lambda c, tid: {"id": tid, "tenant_id": "t1", "user_id": "owner_1"},
            list_events=lambda c, tid, after_id=0: [{"id": 1}],
        ),
    )
    other = Principal("other_u", "t1", "staff", "员工", 1, 1, False, [], {})
    owner = Principal("owner_1", "t1", "staff", "员工", 1, 1, False, [], {})
    with pytest.raises(Denied):
        host_service.thread_events(fake_store, other, "thread_1")
    assert host_service.thread_events(fake_store, owner, "thread_1") == [{"id": 1}]

    init_state = {
        "job_id": "j_delta",
        "tenant_id": "t1",
        "keyword": "K",
        "user_query": "Q",
        "evidence_pool": [
            {"evidence_id": "old_1", "channel": "web", "status": "ok", "summary": "旧"}
        ],
        "invalidated_evidence_ids": [],
        "audit_trail": [],
        "artifacts": [],
        "steering_inbox": [],
        "steering_event_ids": [],
        "compactions": [],
        "working_memory": {},
        "long_term_memory": [],
        "context_stats": {},
    }
    loop = _LeadLoop(init_state)
    try:
        loop.board.merge(
            {
                "evidence_pool": [
                    {"evidence_id": "new_2", "channel": "web", "status": "ok", "summary": "新"}
                ]
            }
        )
        loop.actions.finished = True
        delta = loop.finish()
        assert [ev["evidence_id"] for ev in delta["evidence_pool"]] == ["new_2"]
    finally:
        loop.close()
