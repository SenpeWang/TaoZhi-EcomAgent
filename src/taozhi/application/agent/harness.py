"""通用 Agent 循环：PromptPlan、LLM、工具、状态、预算与取消。"""
from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Callable, Literal, Mapping

from taozhi.domain.prompt_harness import PromptPlan


@dataclass(frozen=True)
class AgentAction:
    """Agent 单步动作：调用工具或结束。"""

    kind: Literal["call_tool", "finish"]
    tool_name: str = ""
    arguments: Mapping[str, Any] = field(default_factory=dict)
    output: str = ""

    @classmethod
    def call_tool(cls, name: str, arguments: Mapping[str, Any] | None = None) -> "AgentAction":
        """构造工具调用动作。"""
        return cls(kind="call_tool", tool_name=name, arguments=dict(arguments or {}))

    @classmethod
    def finish(cls, output: str = "") -> "AgentAction":
        """构造结束动作。"""
        return cls(kind="finish", output=output)


@dataclass
class AgentState:
    """Agent 循环中的可观测状态。"""

    observations: list[dict[str, Any]] = field(default_factory=list)
    step: int = 0
    output: str = ""
    stop_reason: str = ""


@dataclass(frozen=True)
class AgentResult:
    """Agent 运行结果。"""

    status: Literal["finished", "budget_exhausted", "cancelled", "failed"]
    output: str
    state: AgentState
    stop_reason: str = ""


class AgentHarness:
    """只负责循环；业务策略由 prompt/parse 回调提供。"""

    def __init__(
        self,
        *,
        model: Any,
        tools: Any,
        max_steps: int = 8,
        clock: Callable[[], float] = time.monotonic,
        is_cancelled: Callable[[], bool] | None = None,
        deadline_seconds: float | None = None,
        schema: Any = None,
    ) -> None:
        """初始化循环约束。"""
        if max_steps < 1:
            raise ValueError("max_steps 必须大于 0")
        self.model = model
        self.tools = tools
        self.max_steps = max_steps
        self.clock = clock
        self.is_cancelled = is_cancelled or (lambda: False)
        self.deadline_seconds = deadline_seconds
        self.schema = schema

    def run(
        self,
        *,
        prompt: Callable[[AgentState], PromptPlan],
        parse: Callable[[Any, AgentState], AgentAction],
        initial_state: AgentState | None = None,
    ) -> AgentResult:
        """执行 Agent 循环，直到结束、预算耗尽、取消或失败。"""
        state = initial_state or AgentState()
        started_at = self.clock()
        while state.step < self.max_steps:
            if self.is_cancelled():
                state.stop_reason = "cancelled"
                return AgentResult("cancelled", state.output, state, "cancelled")
            if self.deadline_seconds is not None and self.clock() - started_at >= self.deadline_seconds:
                state.stop_reason = "deadline_exceeded"
                return AgentResult("budget_exhausted", state.output, state, "deadline_exceeded")
            plan = prompt(state)
            try:
                raw = self.model.generate(plan, schema=self.schema)
            except Exception as exc:
                state.stop_reason = f"model_error:{type(exc).__name__}"
                return AgentResult("failed", state.output, state, state.stop_reason)
            try:
                action = parse(raw, state)
            except Exception as exc:
                state.stop_reason = f"invalid_action:{type(exc).__name__}"
                return AgentResult("failed", state.output, state, state.stop_reason)
            if action.kind == "finish":
                state.output = action.output
                return AgentResult("finished", state.output, state, "finished")
            if action.kind != "call_tool" or not action.tool_name:
                state.stop_reason = "invalid_action"
                return AgentResult("failed", state.output, state, state.stop_reason)
            state.step += 1
            try:
                outcome = self.tools.call(
                    action.tool_name,
                    dict(action.arguments),
                    remaining_seconds=(
                        None if self.deadline_seconds is None
                        else max(0.0, self.deadline_seconds - (self.clock() - started_at))
                    ),
                    cancel_event=None,
                )
            except Exception as exc:
                outcome = {"status": "error", "error": str(exc), "error_type": type(exc).__name__}
            state.observations.append({
                "step": state.step,
                "tool": action.tool_name,
                "arguments": dict(action.arguments),
                "observation": outcome,
            })
        state.stop_reason = "max_steps"
        return AgentResult("budget_exhausted", state.output, state, "max_steps")