"""调研任务的工作记忆：目标、计划、决策、已完成任务与证据索引。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


@dataclass
class WorkingMemory:
    """一次调研任务的结构化工作记忆。"""

    goal: str = ""
    outline: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    completed_tasks: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    steering: list[str] = field(default_factory=list)
    evidence_index: list[dict] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> "WorkingMemory":
        """从检查点字典恢复工作记忆；缺字段按空值处理。"""
        data = dict(raw or {})
        return cls(
            goal=str(data.get("goal") or ""),
            outline=[str(item) for item in (data.get("outline") or []) if item],
            decisions=[str(item) for item in (data.get("decisions") or []) if item],
            completed_tasks=[str(item) for item in (data.get("completed_tasks") or []) if item],
            open_questions=[str(item) for item in (data.get("open_questions") or []) if item],
            steering=[str(item) for item in (data.get("steering") or []) if item],
            evidence_index=[dict(item) for item in (data.get("evidence_index") or []) if isinstance(item, Mapping)],
        )

    def to_dict(self) -> dict:
        """序列化为可写入检查点的字典。"""
        return {
            "goal": self.goal,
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
            index.append({
                "evidence_id": evidence_id,
                "role": str(item.get("role") or ""),
                "channel": str(item.get("channel") or ""),
                "status": str(item.get("status") or ""),
            })
        if index:
            self.evidence_index = index

    def render(self, *, max_chars: int) -> str:
        """把工作记忆渲染成 prompt 段，超出字符预算时如实截断。"""
        lines = [f"任务目标：{self.goal}"]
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
