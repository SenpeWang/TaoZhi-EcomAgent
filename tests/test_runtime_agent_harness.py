"""AgentHarness 公共循环契约测试。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from taozhi.application.agent.harness import AgentAction, AgentHarness, AgentState
from taozhi.domain.prompt_harness import PromptPlan, build_prompt_plan


@dataclass
class _FakeModel:
    """按顺序返回预置结构化结果的模型桩。"""

    outputs: list[Any]
    calls: list[PromptPlan]

    def generate(self, plan: PromptPlan, *, schema: Any = None) -> Any:
        """记录 PromptPlan 并返回下一条预置输出。"""
        self.calls.append(plan)
        return self.outputs.pop(0)


class _FakeTools:
    """记录工具调用并返回固定 outcome 的工具桩。"""

    def __init__(self, outcomes: list[Any]):
        self.outcomes = outcomes
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def specs(self):
        """返回空工具目录，harness 测试不依赖真实 MCP。"""
        return ()

    def call(self, name: str, arguments: dict[str, Any], *, remaining_seconds=None, cancel_event=None):
        """记录调用并返回下一条 outcome。"""
        self.calls.append((name, dict(arguments)))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _plan(state: AgentState) -> PromptPlan:
    """用状态构造每步 PromptPlan，验证动态观测在 user。"""
    return build_prompt_plan(
        system="静态系统",
        tools=(),
        schema_text="schema",
        user=f"step={state.step}; observations={state.observations}",
    )


def _parse(raw: Any, state: AgentState) -> AgentAction:
    """把 fake 模型输出解析为工具或结束动作。"""
    if raw.get("finish"):
        return AgentAction.finish(str(raw.get("output") or ""))
    return AgentAction.call_tool(str(raw["tool"]), dict(raw.get("arguments") or {}))


def test_harness_runs_tool_then_finish() -> None:
    """模型先请求工具、再结束：harness 执行工具并返回结论。"""
    model = _FakeModel([{"tool": "search_web", "arguments": {"query": "x"}},
                        {"finish": True, "output": "完成"}], [])
    tools = _FakeTools([{"status": "ok", "items": [1]}])
    harness = AgentHarness(model=model, tools=tools, max_steps=4)
    result = harness.run(prompt=_plan, parse=_parse)
    assert result.status == "finished"
    assert result.output == "完成"
    assert tools.calls == [("search_web", {"query": "x"})]
    assert result.state.observations[0]["observation"]["status"] == "ok"
    assert len(model.calls) == 2


def test_tool_error_is_observation_not_crash() -> None:
    """工具抛错时记录 error observation，下一步仍可结束。"""
    model = _FakeModel([{"tool": "search_web", "arguments": {}},
                        {"finish": True, "output": "降级完成"}], [])
    tools = _FakeTools([RuntimeError("network down")])
    harness = AgentHarness(model=model, tools=tools, max_steps=3)
    result = harness.run(prompt=_plan, parse=_parse)
    assert result.status == "finished"
    observation = result.state.observations[0]["observation"]
    assert observation["status"] == "error"
    assert "network down" in observation["error"]


def test_budget_exhaustion_returns_explicit_reason() -> None:
    """模型持续调用工具时，max_steps 必须明确终止。"""
    model = _FakeModel([{"tool": "search_web", "arguments": {}} for _ in range(3)], [])
    tools = _FakeTools([{"status": "ok"} for _ in range(3)])
    harness = AgentHarness(model=model, tools=tools, max_steps=2)
    result = harness.run(prompt=_plan, parse=_parse)
    assert result.status == "budget_exhausted"
    assert result.stop_reason
    assert len(tools.calls) == 2


def test_cancel_stops_before_next_model_call() -> None:
    """取消信号在下一次模型调用前生效。"""
    model = _FakeModel([{"tool": "search_web", "arguments": {}}], [])
    tools = _FakeTools([{"status": "ok"}])
    state = {"cancelled": False}

    def is_cancelled() -> bool:
        """第一次调用后变为取消。"""
        if state["cancelled"]:
            return True
        state["cancelled"] = True
        return False

    harness = AgentHarness(model=model, tools=tools, max_steps=3, is_cancelled=is_cancelled)
    result = harness.run(prompt=_plan, parse=_parse)
    assert result.status == "cancelled"
    assert len(tools.calls) == 1


def test_invalid_action_fails_explicitly() -> None:
    """动作解析失败必须返回 failed，不得静默结束。"""
    model = _FakeModel([{"unexpected": True}], [])
    tools = _FakeTools([])
    harness = AgentHarness(model=model, tools=tools, max_steps=2)
    result = harness.run(prompt=_plan, parse=_parse)
    assert result.status == "failed"
    assert result.stop_reason