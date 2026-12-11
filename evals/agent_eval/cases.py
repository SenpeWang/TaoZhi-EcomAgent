"""调研评测目录，包含实际调研任务与固定证据的合成回放任务。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from evals import runtime_snapshot


def load_cases_for_version(version: str) -> list[dict]:
    """按版本加载 Agent 用例目录（合并线上用例与合成回放用例）。

    Args:
        version: 数据集版本，例如 agent_v1_20261203。

    Returns:
        合并线上与合成用例后的完整目录。
    """
    runtime_snapshot.verify_corpus(version)
    base_dir = Path(__file__).resolve().parents[1] / "datasets" / version
    path = base_dir / "research_cases.json"
    if not path.is_file():
        raise ValueError(f"未找到 Agent 调研用例集：{version}")
    catalog = json.loads(path.read_text(encoding="utf-8"))
    if catalog.get("schema_version") != 1:
        raise ValueError("无法识别调研用例集版本")
    cases = catalog["cases"]
    if not cases:
        raise ValueError("Agent 调研用例集为空")
    live_path = base_dir / "research_live_cases.json"
    if not live_path.is_file():
        raise ValueError(f"未找到 Agent 线上用例集：{version}")
    live = json.loads(live_path.read_text(encoding="utf-8"))["cases"]
    return list(live) + cases


def _load_benchmark_cases() -> list[dict]:
    """读取当前 Agent 默认数据集。"""
    return load_cases_for_version(runtime_snapshot.current_dataset_version("agent"))


AGENT_BENCHMARK_CASES: List[Dict[str, Any]] = _load_benchmark_cases()
