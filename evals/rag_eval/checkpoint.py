"""RAG 评测逐例断点续跑（Checkpoint）与失败用例提取工具。

采用按行追加的线程安全 JSONL 格式存储已完成用例记录，唯一键为
``(phase, case_id, round_idx)``（其中 ``phase`` 为 ``"retrieval"`` 或
``"behavior"``，``round_idx`` 为从 ``0`` 开始的整数轮次索引）。
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any


class CheckpointStore:
    """线程安全、原子落盘的 JSONL 断点存储器。"""

    def __init__(self, path: Path | str | None) -> None:
        """初始化断点存储器。

        Args:
            path: JSONL 断点文件路径；为 None 时所有读写操作退化为空操作。
        """
        self.path: Path | None = Path(path) if path is not None else None
        self._lock = threading.Lock()

    def load(self) -> dict[tuple[str, str, int], dict[str, Any]]:
        """加载断点文件并按最新有效记录幂等去重。

        遇到空行或截断/损坏的 JSON 行时安全跳过，仅保留合法的
        ``(phase, case_id, round_idx) -> payload`` 映射；同一键若出现多次，
        以最后一次出现的有效记录为准。

        Returns:
            按 ``(phase, case_id, round_idx)`` 索引的负载字典。
        """
        if self.path is None or not self.path.exists():
            return {}
        records: dict[tuple[str, str, int], dict[str, Any]] = {}
        with self.path.open("r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                phase = entry.get("phase")
                case_id = entry.get("case_id")
                round_raw = entry.get("round")
                payload = entry.get("payload")
                if not isinstance(phase, str) or not phase:
                    continue
                if not isinstance(case_id, str) or not case_id:
                    continue
                if isinstance(round_raw, bool) or round_raw is None:
                    continue
                try:
                    round_idx = int(round_raw)
                except (TypeError, ValueError):
                    continue
                if round_idx < 0 or not isinstance(payload, dict):
                    continue
                records[(phase, case_id, round_idx)] = payload
        return records

    def record(
        self,
        phase: str,
        case_id: str,
        round_idx: int,
        payload: dict[str, Any],
    ) -> None:
        """线程安全地追加单条用例断点并刷盘。

        Args:
            phase: 评测阶段名称（``"retrieval"`` 或 ``"behavior"``）。
            case_id: 用例编号。
            round_idx: 从 0 开始的轮次索引（检索层固定为 0）。
            payload: 需要缓存的逐例结果字典。

        Raises:
            ValueError: 当 ``round_idx`` 小于 0 或 ``phase``/``case_id`` 为空时抛出。
        """
        if self.path is None:
            return
        if not phase or not case_id:
            raise ValueError("phase 与 case_id 不能为空")
        round_no = int(round_idx)
        if round_no < 0:
            raise ValueError(f"round_idx 必须 >= 0，收到 {round_idx!r}")
        entry = {
            "phase": str(phase),
            "case_id": str(case_id),
            "round": round_no,
            "payload": payload,
        }
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())


def failed_retrieval_ids(report: Mapping[str, Any]) -> set[str]:
    """从报告中提取检索层零召回或带错误标记的用例编号集合。

    Args:
        report: 解析后的评测报告字典。

    Returns:
        需要重跑的检索层用例编号集合。
    """
    retrieval = report.get("retrieval")
    if not isinstance(retrieval, Mapping):
        return set()
    per_case = retrieval.get("per_case")
    if not isinstance(per_case, list):
        return set()
    failed: set[str] = set()
    for item in per_case:
        if not isinstance(item, Mapping):
            continue
        cid = str(item.get("case_id") or item.get("id") or "").strip()
        if not cid:
            continue
        err_kind = str(item.get("error_kind") or "").strip()
        has_error = bool(item.get("error")) or err_kind in ("infra", "business") or bool(err_kind)
        metrics_obj = item.get("metrics")
        recall8 = metrics_obj.get("recall@8") if isinstance(metrics_obj, Mapping) else None
        zero_recall = (
            recall8 is not None and not isinstance(recall8, bool) and float(recall8) == 0.0
        )
        if has_error or zero_recall:
            failed.add(cid)
    return failed


def failed_behavior_ids(report: Mapping[str, Any]) -> set[str]:
    """从报告中提取行为层未通过或包含异常类型的用例编号集合。

    Args:
        report: 解析后的评测报告字典。

    Returns:
        需要重跑的行为层用例编号集合。
    """
    behavior = report.get("behavior")
    if not isinstance(behavior, Mapping):
        return set()
    detail = behavior.get("detail")
    if not isinstance(detail, list):
        return set()
    failed: set[str] = set()
    for item in detail:
        if not isinstance(item, Mapping):
            continue
        cid = str(item.get("id") or item.get("case_id") or "").strip()
        if not cid:
            continue
        err_kind = str(item.get("error_kind") or "").strip()
        if not item.get("pass") or err_kind in ("infra", "business") or bool(err_kind):
            failed.add(cid)
    return failed


def failed_case_ids(report: Mapping[str, Any]) -> set[str]:
    """合并提取报告中检索层与行为层失败或带异常标记的用例编号。

    Args:
        report: 解析后的评测报告字典。

    Returns:
        所有失败或异常用例编号的并集。
    """
    return failed_retrieval_ids(report) | failed_behavior_ids(report)


def failed_case_ids_from_report(report_path: Path | str) -> set[str]:
    """读取历史 JSON 评测报告文件并提取失败或异常用例编号集合。

    Args:
        report_path: 历史评测报告 JSON 文件路径。

    Returns:
        失败或存在 ``infra``/``business`` 异常的用例编号集合。
    """
    data = json.loads(Path(report_path).read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        return set()
    return failed_case_ids(data)


__all__ = [
    "CheckpointStore",
    "failed_behavior_ids",
    "failed_case_ids",
    "failed_case_ids_from_report",
    "failed_retrieval_ids",
]
