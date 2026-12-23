"""Router 决策：委托统一 EntryGateway 完成指代改写、任务关联与路由裁决。

Router 只决定「把输入派给哪个 Mission/Worker、直通速答、停止、澄清或忽略」，
不再单独维护带废弃 reason 字段的二套 LLM Schema。
"""

from __future__ import annotations

from dataclasses import dataclass

from taozhi.application.orchestration.entry_gateway import EntryRequest, resolve_entry
from taozhi.domain.entry_gateway import RESEARCH_ROUTES, EntryPlan, EntryRoute
from taozhi.domain.research_host import InputDecision, MessagePurpose


@dataclass(frozen=True)
class RouterDecision:
    """Router 决策的领域投影。"""

    decision: InputDecision
    route: EntryRoute = "deep_research"
    standalone_query: str = ""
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
            if self.decision == InputDecision.ACCEPT and not self.mission_id
            else MessagePurpose.USER_FOLLOWUP
        )


def decision_from_entry_plan(plan: EntryPlan) -> RouterDecision:
    """将统一入口网关产出的 EntryPlan 投影为 Research Host 的 RouterDecision。"""
    if plan.mode == "refused":
        return RouterDecision(
            InputDecision.IGNORE,
            route="ignore",
            standalone_query=plan.standalone_query,
            reason="disclosure_refused",
            question=plan.refusal_message,
            ask=True,
        )
    if plan.route == "mission_stop":
        return RouterDecision(
            InputDecision.STOP,
            route="mission_stop",
            standalone_query=plan.standalone_query,
            mission_id=plan.target_mission_id,
            reason="mission_stop",
        )
    if plan.route == "ignore":
        return RouterDecision(
            InputDecision.IGNORE,
            route="ignore",
            standalone_query=plan.standalone_query,
            reason="ignore",
        )
    if plan.route == "clarify":
        return RouterDecision(
            InputDecision.IGNORE,
            route="clarify",
            standalone_query=plan.standalone_query,
            reason="clarify",
            question=plan.clarification_question,
            ask=True,
        )
    if plan.route == "mission_followup" and plan.target_mission_id:
        return RouterDecision(
            InputDecision.ACCEPT,
            route="mission_followup",
            standalone_query=plan.standalone_query,
            mission_id=plan.target_mission_id,
            scope=plan.standalone_query[:500],
            reason="mission_followup",
        )
    route: EntryRoute = "quick_answer" if plan.route == "quick_answer" else "deep_research"
    title = (
        plan.mission_title or plan.standalone_query.strip().replace("\n", " ")[:60] or "市场调研"
    )
    return RouterDecision(
        InputDecision.ACCEPT,
        route=route,
        standalone_query=plan.standalone_query,
        title=title,
        scope=plan.standalone_query[:500],
        reason=route,
    )


def decide_router_action(
    content: str,
    missions: list[dict],
    *,
    use_model: bool = True,
    entry_plan: EntryPlan | None = None,
) -> RouterDecision:
    """决定一条用户输入的 Router 动作：优先复用已有 EntryPlan，否则调用统一 EntryGateway。"""
    if entry_plan is not None:
        return decision_from_entry_plan(entry_plan)
    plan = resolve_entry(
        EntryRequest(
            raw_query=content,
            allowed_routes=RESEARCH_ROUTES,
            default_route="deep_research",
            active_missions=tuple(missions),
            use_model=use_model,
        )
    )
    return decision_from_entry_plan(plan)


def routing_question(decision: RouterDecision) -> str:
    """返回需要向用户展示的路由问题文案。"""
    return decision.question or "请说明要针对哪一个调研任务继续，或直接描述新的调研目标。"
