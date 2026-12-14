"""调研任务的工作记忆：目标、步骤进度、计划、决策、已完成任务与证据索引。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

_STEP_STATUSES = ("pending", "in_progress", "completed")
_STEP_MARKERS = {"completed": "[✓]", "in_progress": "[→]", "pending": "[○]"}


def _coerce_step_id(value: Any) -> int:
    """把步骤编号归一为正整数；非法值返回 0。"""
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def normalize_working_steps(
    raw_steps: Sequence[Mapping[str, Any]],
    previous: Sequence[Mapping[str, Any]],
    *,
    max_steps: int,
    title_chars: int,
    notes_chars: int,
) -> tuple[list[dict], int]:
    """校验并归一模型给出的工作步骤，返回 (步骤列表, 丢弃条数)。

    规则：非法项丢弃、同编号后者覆盖、completed 不回退、至多一个 in_progress、
    缺失的旧 completed/in_progress 步骤保留、超出条数上限截断、文本按配置截断。

    Args:
        raw_steps: 模型本轮输出的步骤。
        previous: 上一轮已保存的步骤。
        max_steps: 允许保留的最大步骤数。
        title_chars: 步骤标题最大字符数。
        notes_chars: 备注最大字符数。

    Returns:
        归一后的步骤列表与被丢弃/截断的条数。
    """
    previous_by_id: dict[int, dict] = {}
    for item in previous:
        if not isinstance(item, Mapping):
            continue
        step_id = _coerce_step_id(item.get("id"))
        if step_id:
            previous_by_id[step_id] = dict(item)

    merged: dict[int, dict] = {}
    dropped = 0
    for raw in raw_steps:
        if not isinstance(raw, Mapping):
            dropped += 1
            continue
        step_id = _coerce_step_id(raw.get("id"))
        title = str(raw.get("title") or "").strip()
        if not step_id or not title:
            dropped += 1
            continue
        status = str(raw.get("status") or "").strip()
        if status not in _STEP_STATUSES:
            status = "pending"
            dropped += 1
        notes = str(raw.get("notes") or "").strip()
        merged[step_id] = {
            "id": step_id,
            "title": title[: max(1, int(title_chars))],
            "status": status,
            "notes": notes[: max(0, int(notes_chars))],
        }

    for step_id, item in merged.items():
        old = previous_by_id.get(step_id)
        if old is not None and str(old.get("status")) == "completed":
            item["status"] = "completed"

    for step_id, old in previous_by_id.items():
        if step_id in merged:
            continue
        status = str(old.get("status") or "")
        if status not in ("completed", "in_progress"):
            continue
        merged[step_id] = {
            "id": step_id,
            "title": str(old.get("title") or "")[: max(1, int(title_chars))],
            "status": status,
            "notes": str(old.get("notes") or "")[: max(0, int(notes_chars))],
        }

    ordered = [merged[step_id] for step_id in sorted(merged)]
    if len(ordered) > max_steps:
        dropped += len(ordered) - int(max_steps)
        ordered = ordered[: int(max_steps)]

    seen_progress = False
    for item in ordered:
        if item["status"] != "in_progress":
            continue
        if seen_progress:
            item["status"] = "pending"
            dropped += 1
        else:
            seen_progress = True
    return ordered, dropped


@dataclass
class WorkingMemory:
    """一次调研任务的结构化工作记忆。"""

    goal: str = ""
    steps: list[dict] = field(default_factory=list)
    outline: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    completed_tasks: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    steering: list[str] = field(default_factory=list)
    evidence_index: list[dict] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> WorkingMemory:
        """从检查点字典恢复工作记忆；缺字段按空值处理。"""
        data = dict(raw or {})
        return cls(
            goal=str(data.get("goal") or ""),
            steps=[dict(item) for item in (data.get("steps") or []) if isinstance(item, Mapping)],
            outline=[str(item) for item in (data.get("outline") or []) if item],
            decisions=[str(item) for item in (data.get("decisions") or []) if item],
            completed_tasks=[str(item) for item in (data.get("completed_tasks") or []) if item],
            open_questions=[str(item) for item in (data.get("open_questions") or []) if item],
            steering=[str(item) for item in (data.get("steering") or []) if item],
            evidence_index=[
                dict(item)
                for item in (data.get("evidence_index") or [])
                if isinstance(item, Mapping)
            ],
        )

    def to_dict(self) -> dict:
        """序列化为可写入检查点的字典。"""
        return {
            "goal": self.goal,
            "steps": [dict(item) for item in self.steps],
            "outline": list(self.outline),
            "decisions": list(self.decisions),
            "completed_tasks": list(self.completed_tasks),
            "open_questions": list(self.open_questions),
            "steering": list(self.steering),
            "evidence_index": [dict(item) for item in self.evidence_index],
        }

    def update_from_turn(
        self,
        *,
        decision_reason: str,
        outline: Sequence[str],
        steering: Sequence[str],
        tasks: Sequence[Mapping[str, Any]],
        evidence: Sequence[Mapping[str, Any]],
        open_questions: Sequence[str],
    ) -> None:
        """用本轮决策、任务板与证据更新工作记忆。

        Args:
            decision_reason: 本轮调度决策理由。
            outline: 当前研报大纲。
            steering: 累计动态干预指令。
            tasks: Team 任务板记录，含 task_id/status/goal。
            evidence: 当前有效证据包。
            open_questions: 尚未覆盖的信息缺口。
        """
        self.outline = [str(item) for item in outline if item]
        self.steering = [str(item) for item in steering if item]
        self.open_questions = [str(item) for item in open_questions if item]
        reason = str(decision_reason or "").strip()
        if reason and reason not in self.decisions:
            self.decisions.append(reason)
        completed: list[str] = []
        for task in tasks:
            task_id = str(task.get("task_id") or "")
            if not task_id:
                continue
            status = str(task.get("status") or "")
            goal = str(task.get("goal") or "")
            completed.append(f"{task_id} [{status}] {goal}")
        if completed:
            self.completed_tasks = completed
        index: list[dict] = []
        for item in evidence:
            evidence_id = str(item.get("evidence_id") or "")
            if not evidence_id:
                continue
            index.append(
                {
                    "evidence_id": evidence_id,
                    "role": str(item.get("role") or ""),
                    "channel": str(item.get("channel") or ""),
                    "status": str(item.get("status") or ""),
                }
            )
        if index:
            self.evidence_index = index

    def render(self, *, max_chars: int) -> str:
        """把工作记忆渲染成 prompt 段，超出字符预算时如实截断。"""
        lines = [f"任务目标：{self.goal}"]
        if self.steps:
            done = sum(1 for step in self.steps if str(step.get("status")) == "completed")
            lines.append(f"任务进度（{done}/{len(self.steps)}）：")
            for step in self.steps:
                marker = _STEP_MARKERS.get(str(step.get("status")), _STEP_MARKERS["pending"])
                notes = str(step.get("notes") or "").strip()
                suffix = f"（备注：{notes}）" if notes else ""
                lines.append(f"  {marker} {step.get('id')}. {step.get('title')}{suffix}")
        if self.outline:
            lines.append("研报计划：" + " / ".join(self.outline))
        if self.completed_tasks:
            lines.append("Team 任务与状态：" + "；".join(self.completed_tasks))
        if self.decisions:
            lines.append("最近决策：" + "；".join(self.decisions))
        if self.open_questions:
            lines.append("开放问题：" + "；".join(self.open_questions))
        if self.steering:
            lines.append("累计干预：" + "；".join(self.steering))
        text = "\n".join(lines)
        if max_chars > 0 and len(text) > max_chars:
            text = text[:max_chars].rsplit("\n", 1)[0] + "\n…（工作记忆已按预算截断）"
        return text
