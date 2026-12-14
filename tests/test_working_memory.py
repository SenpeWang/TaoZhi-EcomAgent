"""任务工作记忆的更新、序列化与渲染契约。"""

from __future__ import annotations

from taozhi.application.memory.working import WorkingMemory, normalize_working_steps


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


def test_normalize_steps_enforces_budget_and_monotonic_status():
    """步骤归一去重、限条数、禁回退，并保留旧完成项。"""
    previous = [
        {"id": 1, "title": "采集定价", "status": "completed", "notes": "12 条"},
        {"id": 2, "title": "核查货源", "status": "in_progress", "notes": ""},
    ]
    raw = [
        {"id": 1, "title": "采集定价", "status": "in_progress", "notes": "回退尝试"},
        {"id": 2, "title": "核查货源", "status": "in_progress", "notes": "换词重试"},
        {"id": 2, "title": "核查货源", "status": "completed", "notes": "完成"},
        {"id": 3, "title": "   ", "status": "pending"},
        {"id": "x", "title": "非法编号", "status": "pending"},
    ]
    steps, dropped = normalize_working_steps(
        raw,
        previous,
        max_steps=10,
        title_chars=120,
        notes_chars=500,
    )
    assert [step["id"] for step in steps] == [1, 2]
    assert steps[0]["status"] == "completed"
    assert steps[1]["status"] == "completed"
    assert steps[1]["notes"] == "完成"
    assert dropped >= 2


def test_normalize_steps_keeps_single_in_progress_and_caps_length():
    """同时最多一个进行中步骤，超出条数上限时截断并计数。"""
    raw = [
        {"id": 1, "title": "步骤一", "status": "in_progress"},
        {"id": 2, "title": "步骤二", "status": "in_progress"},
        {"id": 3, "title": "步骤三", "status": "pending"},
    ]
    steps, dropped = normalize_working_steps(
        raw,
        [],
        max_steps=2,
        title_chars=120,
        notes_chars=5,
    )
    assert [step["id"] for step in steps] == [1, 2]
    assert [step["status"] for step in steps] == ["in_progress", "pending"]
    assert dropped == 2


def test_render_shows_step_tree_markers_and_notes():
    """渲染输出步骤树标记、完成计数与备注，且受字符预算约束。"""
    memory = WorkingMemory(
        goal="保温杯",
        steps=[
            {"id": 1, "title": "采集定价", "status": "completed", "notes": "12 条"},
            {"id": 2, "title": "核查货源", "status": "in_progress", "notes": "换词重试"},
            {"id": 3, "title": "撰写报告", "status": "pending", "notes": ""},
        ],
    )
    rendered = memory.render(max_chars=2000)
    assert "任务进度（1/3）" in rendered
    assert "[✓] 1. 采集定价（备注：12 条）" in rendered
    assert "[→] 2. 核查货源" in rendered and "[○] 3. 撰写报告" in rendered
    assert "工作记忆已按预算截断" in memory.render(max_chars=20)


def test_serialization_keeps_steps():
    """工作记忆往返序列化保留步骤清单。"""
    memory = WorkingMemory(
        goal="保温杯",
        steps=[
            {"id": 1, "title": "采集定价", "status": "completed", "notes": "12 条"},
        ],
    )
    restored = WorkingMemory.from_dict(memory.to_dict())
    assert restored.steps == memory.steps
