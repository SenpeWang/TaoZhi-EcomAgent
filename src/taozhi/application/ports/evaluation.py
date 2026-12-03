"""评测中心应用端口：数据集注册、批次、发布与基线。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class EvaluationError(Exception):
    """评测端口错误基类。"""


class DatasetNotFound(EvaluationError):
    """数据集版本不存在。"""


class ReportInvalid(EvaluationError):
    """报告校验失败。"""


@runtime_checkable
class DatasetRegistry(Protocol):
    """数据集描述符注册与查询。"""

    def register(self, version: str) -> dict[str, Any]:
        """注册版本并返回登记结果。"""
        ...

    def resolve(self, suite: str) -> str:
        """返回套件当前版本。"""
        ...


@runtime_checkable
class EvaluationRepository(Protocol):
    """评测批次与逐例结果持久化。"""

    def save_run(self, payload: dict[str, Any]) -> str:
        """保存批次并返回批次编号。"""
        ...

    def save_cases(self, run_id: str, cases: list[dict[str, Any]]) -> None:
        """保存逐例结果。"""
        ...


@runtime_checkable
class BaselineService(Protocol):
    """激活基线。"""

    def activate(self, run_id: str, note: str) -> None:
        """把批次设为 active 基线。"""
        ...