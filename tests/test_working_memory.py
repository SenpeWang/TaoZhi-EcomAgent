"""任务工作记忆的更新、序列化与渲染契约。"""
from __future__ import annotations

from taozhi.application.memory.working import WorkingMemory


def _update(memory: WorkingMemory, **overrides) -> None:
    """按默认参数更新一次工作记忆，便于聚焦单个断言。"""
    payload = {
        "decision_reason": "先查全网口碑",
        "outline": ["市场概况", "价格带"],
        "steering": ["只看华东"],
        "tasks": [{"task_id": "t1", "status": "done", "goal": "查口碑"}],
        "evidence": [{"evidence_id": "e1", "role": "市场情报", "channel": "web", "status": "ok"}],
        "open_questions": ["缺工厂报价"],
    }
    payload.update(overrides)
    memory.update_from_turn(**payload)


def test_update_from_turn_records_structure_and_dedupes_decisions():
    """每轮更新写入计划、任务、证据索引，重复决策不重复记录。"""
    memory = WorkingMemory(goal="保温杯")
    _update(memory)
    _update(memory)
    assert memory.outline == ["市场概况", "价格带"]
    assert memory.completed_tasks == ["t1 [done] 查口碑"]
    assert memory.decisions == ["先查全网口碑"]
    assert memory.evidence_index[0]["evidence_id"] == "e1"
    assert memory.open_questions == ["缺工厂报价"]


def test_roundtrip_serialization_keeps_fields():
    """序列化往返不丢字段。"""
    memory = WorkingMemory(goal="保温杯")
    _update(memory)
    restored = WorkingMemory.from_dict(memory.to_dict())
    assert restored.goal == "保温杯"
    assert restored.completed_tasks == memory.completed_tasks
    assert restored.evidence_index == memory.evidence_index


def test_render_marks_truncation_when_over_budget():
    """超出字符预算时渲染结果必须显式标注截断。"""
    memory = WorkingMemory(goal="保温杯")
    _update(memory)
    rendered = memory.render(max_chars=10)
    assert "工作记忆已按预算截断" in rendered
    assert "保温杯" in memory.render(max_chars=1000)
