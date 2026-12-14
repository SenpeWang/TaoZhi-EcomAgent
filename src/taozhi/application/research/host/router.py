"""Router 决策：dispatch-only 的结构化简拉与确定性兜底。

Router 只决定「把输入派给哪个 Mission/Worker、停止或忽略」，不读取证据、
不总结 Worker 回复、不回答业务问题。模型不可用时使用确定性规则保证系统可运行。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from taozhi.domain.interfaces.model_runtime import ModelTier, get_model_runtime
from taozhi.domain.research_host import InputDecision, MessagePurpose, MissionStatus

from ..prompts import RESEARCH_PROMPTS

_STOP_PATTERN = re.compile(r"^\s*(停止|结束|取消|终止|停一下|不要继续)")
_QUESTION_PREFIX = re.compile(r"^\s*(这个|那|它|上述|刚才)")
_ACK_PATTERN = re.compile(r"^\s*(好的|好|收到|谢谢|明白|了解|可以|ok|OK)[。.!！]?\s*$")


class RouterDecisionSchema(BaseModel):
    """Router 结构化决策：动作、目标 Mission 与路由问题。"""

    action: Literal[
        "assign_mission",
        "send_to_mission_worker",
        "stop_mission",
        "ignore_input",
        "ask_routing_question",
    ] = Field(description="对本次输入的处理动作")
    mission_id: str = Field(default="", description="send/stop 时的目标 Mission 编号")
    title: str = Field(default="", description="assign_mission 时的 Mission 标题")
    scope: str = Field(default="", description="assign_mission 时写明的有界工作范围")
    reason: str = Field(default="", description="处理理由")
    question: str = Field(default="", description="ask_routing_question 时的简短路由问题")


@dataclass(frozen=True)
class RouterDecision:
    """Router 决策的领域投影。"""

    decision: InputDecision
    mission_id: str = ""
    title: str = ""
    scope: str = ""
    reason: str = ""
    question: str = ""
    ask: bool = False

    @property
    def purpose(self) -> MessagePurpose:
        """返回路由到 Worker 时使用的消息用途。"""
        return (
            MessagePurpose.USER_REQUEST
            if self.decision == InputDecision.ACCEPT
            else MessagePurpose.USER_FOLLOWUP
        )


def _fallback_decision(content: str, missions: list[dict]) -> RouterDecision:
    """模型不可用时的确定性路由：停止/活跃 Mission 追问/新建 Mission。"""
    active = [row for row in missions if row["status"] == MissionStatus.ACTIVE.value]
    completed = [row for row in missions if row["status"] == MissionStatus.COMPLETED.value]
    if _STOP_PATTERN.match(content) and (active or completed):
        target = (active or completed)[0]
        return RouterDecision(
            InputDecision.STOP, mission_id=target["id"], reason="用户要求停止调研"
        )
    if active:
        return RouterDecision(
            InputDecision.ACCEPT,
            mission_id=active[0]["id"],
            reason="同一会话存在进行中的 Mission，转交原 Worker",
        )
    if completed and _QUESTION_PREFIX.match(content):
        return RouterDecision(
            InputDecision.ACCEPT,
            mission_id=completed[0]["id"],
            reason="用户追问已有 Mission，重开并转交原 Worker",
        )
    if _ACK_PATTERN.match(content):
        return RouterDecision(InputDecision.IGNORE, reason="纯确认语，无需派工")
    title = content.strip().replace("\n", " ")[:60] or "市场调研"
    return RouterDecision(
        InputDecision.ACCEPT,
        title=title,
        scope=content.strip()[:500],
        reason="新调研请求，创建 Mission 并派工",
    )


def _model_decision(content: str, missions: list[dict]) -> RouterDecision | None:
    """调用 Router 模型获取结构化决策；失败返回 None 交给确定性兜底。"""
    mission_lines = [
        f"- {row['id']} | {row['status']} | {row['title']}" for row in missions[:20]
    ] or ["（当前会话暂无 Mission）"]
    system, user = RESEARCH_PROMPTS.render(
        "research.router.dispatch",
        {"input": content[:4000], "missions": "\n".join(mission_lines)},
    )
    try:
        with get_model_runtime().client() as llm:
            raw = llm.chat_json(
                prompt=user or "",
                schema=RouterDecisionSchema,
                tier=ModelTier.FAST,
                system=system or "",
                retries=1,
            )
        decision = (
            raw
            if isinstance(raw, RouterDecisionSchema)
            else RouterDecisionSchema.model_validate(raw)
        )
    except Exception:
        return None
    mapping = {
        "assign_mission": InputDecision.ACCEPT,
        "send_to_mission_worker": InputDecision.ACCEPT,
        "stop_mission": InputDecision.STOP,
        "ignore_input": InputDecision.IGNORE,
        "ask_routing_question": InputDecision.IGNORE,
    }
    return RouterDecision(
        mapping[decision.action],
        mission_id=decision.mission_id,
        title=decision.title,
        scope=decision.scope,
        reason=decision.reason or decision.action,
        question=decision.question,
        ask=decision.action == "ask_routing_question",
    )


def decide_router_action(
    content: str, missions: list[dict], *, use_model: bool = True
) -> RouterDecision:
    """决定一条用户输入的 Router 动作：优先模型，失败或禁用时确定性兜底。"""
    if use_model:
        decision = _model_decision(content, missions)
        if decision is not None:
            if decision.mission_id and all(row["id"] != decision.mission_id for row in missions):
                decision = RouterDecision(
                    decision.decision,
                    title=decision.title,
                    scope=decision.scope,
                    reason="目标 Mission 不属于本会话",
                )
            return decision
    return _fallback_decision(content, missions)


def routing_question(decision: RouterDecision) -> str:
    """返回需要向用户展示的路由问题文案。"""
    return decision.question or "请说明要针对哪一个调研任务继续，或直接描述新的调研目标。"
