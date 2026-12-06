"""调研 Host 领域模型：Thread/Run、Mission/Worker、消息、交付、检查、验收与账本。

本模块只包含纯领域数据与状态转换规则，不依赖数据库、网络或框架；Host 用例层
负责持久化与模型调用。命名与 Orbit 的 Task/TaskWorker/MessageEnvelope/Delivery/
CheckReceipt/Acceptance/Operation 对应，但使用本仓库既有的 Python 命名风格。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ThreadKind(str, Enum):
    """线程类型：会话入口 Router 或 Mission 专属 Worker。"""
    ROUTER = "router"
    WORKER = "worker"


class MissionStatus(str, Enum):
    """Mission 生命周期：active/completed/stopped。"""
    ACTIVE = "active"
    COMPLETED = "completed"
    STOPPED = "stopped"


class RunPhase(str, Enum):
    """Run 生命周期：排队、提交、运行、终态与暂停。"""
    QUEUED = "queued"
    SUBMITTED = "submitted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    ERROR = "error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class DeliveryStatus(str, Enum):
    """Worker 交付状态：进度、可交付、阻塞、失败。"""
    PROGRESS = "progress"
    READY = "ready"
    BLOCKED = "blocked"
    FAILED = "failed"


class CheckType(str, Enum):
    """通用检查类型（与设计规格 §8 对齐）。"""
    CITATION_GROUNDED = "citation_grounded"
    NUMBERS_SUPPORTED = "numbers_supported"
    TOOL_TRACE_COMPLETE = "tool_trace_complete"
    REPORT_SECTIONS = "report_sections"
    EVIDENCE_COVERAGE = "evidence_coverage"


class CheckOutcome(str, Enum):
    """检查结果：通过、失败、无法判定。"""
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class AcceptanceOutcome(str, Enum):
    """独立验收结果。"""
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class MessagePurpose(str, Enum):
    """消息用途；决定是否对用户可见、是否触发 Worker 模型调用。"""
    USER_REQUEST = "execute_user_request"
    USER_FOLLOWUP = "user_followup"
    STEERING = "steering"
    QUESTION_ANSWER = "question_answer"
    WORKER_HANDBACK = "worker_handback"
    SYSTEM_EVENT = "system_event"


class RoutingStatus(str, Enum):
    """消息路由状态：routing 表示尚未入队，routed 表示已持久入队。"""
    ROUTING = "routing"
    ROUTED = "routed"


class InboxStatus(str, Enum):
    """收件箱消费状态。"""
    PENDING = "pending"
    CLAIMED = "claimed"
    INJECTED = "injected"


class InputDecision(str, Enum):
    """Router 对一次输入的处理决定。"""
    ACCEPT = "accept"
    IGNORE = "ignore"
    STOP = "stop"


MESSAGE_MAX_CHARS = 64000
INBOX_CONTENT_LIMIT = 12000
DEFAULT_REQUIRED_CHECKS = (
    CheckType.CITATION_GROUNDED.value,
    CheckType.NUMBERS_SUPPORTED.value,
    CheckType.TOOL_TRACE_COMPLETE.value,
    CheckType.REPORT_SECTIONS.value,
    CheckType.EVIDENCE_COVERAGE.value,
)

EVENT_STAGE = "stage"
EVENT_RESULT_DELTA = "result_delta"
EVENT_MESSAGE = "message"
EVENT_RUN_STATE = "run_state"
EVENT_DELIVERY = "delivery"
EVENT_ACCEPTANCE = "acceptance"
EVENT_TASK_STATE = "mission_state"


@dataclass(frozen=True)
class MissionPolicy:
    """Mission 的不可变执行与交付策略。"""
    independent_acceptance: bool = True
    required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS
    tool_preset: str = "engineering"
    require_confirmation: bool = False

    def to_dict(self) -> dict[str, Any]:
        """序列化为可直接入库的 JSON 原生字典。"""
        return {
            "independent_acceptance": self.independent_acceptance,
            "required_checks": list(self.required_checks),
            "tool_preset": self.tool_preset,
            "require_confirmation": self.require_confirmation,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "MissionPolicy":
        """从数据库 JSON 恢复策略；缺省字段使用规格默认值。"""
        data = dict(raw or {})
        checks = data.get("required_checks")
        return cls(
            independent_acceptance=bool(data.get("independent_acceptance", True)),
            required_checks=tuple(checks) if isinstance(checks, list) and checks else DEFAULT_REQUIRED_CHECKS,
            tool_preset=str(data.get("tool_preset") or "engineering"),
            require_confirmation=bool(data.get("require_confirmation", False)),
        )


@dataclass(frozen=True)
class Mission:
    """长期调研任务：原始授权、策略与状态。"""
    id: str
    router_thread_id: str
    conversation_id: str
    tenant_id: str
    owner_id: str
    title: str
    original_request: str
    authorization: dict[str, Any]
    policy: MissionPolicy
    mandate_scope: str = ""
    parent_mission_id: str | None = None
    status: MissionStatus = MissionStatus.ACTIVE


@dataclass(frozen=True)
class Run:
    """一次执行尝试，同时承担 run admission 的持久身份。"""
    id: str
    thread_id: str
    mission_id: str | None
    request: dict[str, Any]
    phase: RunPhase = RunPhase.QUEUED
    attempt: int = 1
    job_id: str = ""
    error: str = ""


@dataclass(frozen=True)
class MessageEnvelope:
    """不可变消息信封；id 由来源身份稳定推导，重复投递必须内容一致。"""
    source: str
    source_event_id: str
    event_version: str
    target_thread_id: str
    target_mission_id: str | None
    purpose: MessagePurpose
    content: str
    evidence: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def id(self) -> str:
        """返回稳定的消息编号。"""
        return message_identity(self.source, self.source_event_id,
                                self.target_thread_id, self.event_version)


@dataclass(frozen=True)
class Delivery:
    """Worker 报告/问题交付；ready 必须携带非空自检。"""
    id: str
    mission_id: str
    run_id: str
    revision: str
    status: DeliveryStatus
    summary: str
    report_text: str
    self_check: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    question_id: str | None = None


@dataclass(frozen=True)
class Check:
    """一次通用检查回执。"""
    id: str
    mission_id: str
    run_id: str
    check_type: str
    outcome: CheckOutcome
    subject: str = ""
    coverage: dict[str, Any] = field(default_factory=dict)
    evidence: tuple[dict[str, Any], ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Acceptance:
    """独立验收回执，绑定交付 revision。"""
    id: str
    mission_id: str
    delivery_id: str
    delivery_revision: str
    outcome: AcceptanceOutcome
    checks: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    evidence: tuple[dict[str, Any], ...] = field(default_factory=tuple)


def message_identity(source: str, source_event_id: str, target_thread_id: str,
                     event_version: str) -> str:
    """按来源事件与目标推导稳定消息编号。"""
    payload = [source, source_event_id, target_thread_id, event_version]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()


def mission_transition_allowed(current: MissionStatus, target: MissionStatus,
                               *, by_user: bool = False) -> bool:
    """判断 Mission 状态转换是否合法。

    Args:
        current: 当前状态。
        target: 目标状态。
        by_user: 是否由用户输入触发（只有用户可重开 completed）。

    Returns:
        合法时返回 True。
    """
    if current == target:
        return True
    if current == MissionStatus.ACTIVE:
        return target in (MissionStatus.COMPLETED, MissionStatus.STOPPED)
    if current == MissionStatus.COMPLETED:
        return target == MissionStatus.ACTIVE and by_user
    return False


def run_transition_allowed(current: RunPhase, target: RunPhase) -> bool:
    """判断 Run 状态转换是否合法。"""
    table = {
        RunPhase.QUEUED: {RunPhase.SUBMITTED, RunPhase.CANCELLED, RunPhase.ERROR},
        RunPhase.SUBMITTED: {RunPhase.RUNNING, RunPhase.CANCELLED, RunPhase.ERROR},
        RunPhase.RUNNING: {RunPhase.SUCCEEDED, RunPhase.ERROR, RunPhase.TIMEOUT,
                           RunPhase.CANCELLED, RunPhase.INTERRUPTED},
        RunPhase.INTERRUPTED: {RunPhase.RUNNING, RunPhase.SUCCEEDED, RunPhase.ERROR,
                               RunPhase.TIMEOUT, RunPhase.CANCELLED},
    }
    if current == target:
        return True
    return target in table.get(current, set())


def ready_requires_self_check(delivery: Delivery) -> bool:
    """校验 ready 交付必须携带至少一项自检。"""
    return delivery.status != DeliveryStatus.READY or bool(delivery.self_check)


def mission_delivered(*, policy: MissionPolicy, delivery: Delivery,
                      checks: list[Check], acceptance: Acceptance | None) -> bool:
    """按规格判断 Mission 是否满足完成条件。

    Args:
        policy: Mission 策略。
        delivery: 最新交付。
        checks: 该交付 revision 的检查回执。
        acceptance: 独立验收回执；策略不要求时可为 None。

    Returns:
        交付条件全部满足时返回 True。
    """
    if delivery.status != DeliveryStatus.READY or not ready_requires_self_check(delivery):
        return False
    passed = {check.check_type for check in checks if check.outcome == CheckOutcome.PASS}
    if not set(policy.required_checks) <= passed:
        return False
    if not policy.independent_acceptance:
        return True
    return bool(acceptance and acceptance.outcome == AcceptanceOutcome.PASS
                and acceptance.delivery_revision == delivery.revision)


def delivery_revision(run_id: str, report_sha256: str) -> str:
    """由 run 与报告摘要推导交付 revision。"""
    return hashlib.sha256(f"{run_id}:{report_sha256}".encode("utf-8")).hexdigest()[:32]


def truncate_message_content(content: str) -> tuple[str, bool]:
    """把过长消息截断为带原文指针的模型可见内容。

    Args:
        content: 原始消息正文。

    Returns:
        (入库正文, 是否被截断)；入库正文保留全部原文。
    """
    if len(content) <= MESSAGE_MAX_CHARS:
        return content, False
    return content[:MESSAGE_MAX_CHARS] + "\n[原文过长，已按上限截断]", True


def inbox_content(envelope: MessageEnvelope, message_id: str) -> str:
    """构造投递给 Worker 的收件箱内容：头部元数据 + 原文（超长截断+指针）。"""
    header = {
        "source": envelope.source,
        "source_event_id": envelope.source_event_id,
        "event_version": envelope.event_version,
        "purpose": envelope.purpose.value,
        "message_id": message_id,
    }
    content = envelope.content
    if len(content) > INBOX_CONTENT_LIMIT:
        content = content[:2000] + "\n[原文过长，按 message_id 读取完整内容]"
    return json.dumps(header, ensure_ascii=False) + "\n\n" + content