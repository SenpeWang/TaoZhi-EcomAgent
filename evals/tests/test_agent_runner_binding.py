"""Agent 运行器显式数据集绑定的单元测试。"""
import json
from pathlib import Path

import pytest

from evals.agent_eval.runner import _load_cases_file


def test_load_cases_file_accepts_cases_object(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": [{"id": "A"}]}), encoding="utf-8")
    assert _load_cases_file(path) == [{"id": "A"}]


def test_load_cases_file_accepts_array(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([{"id": "A"}]), encoding="utf-8")
    assert _load_cases_file(path) == [{"id": "A"}]


def test_load_cases_file_rejects_empty_or_invalid(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="结构非法"):
        _load_cases_file(path)
    path.write_text("not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="不可读"):
        _load_cases_file(path)