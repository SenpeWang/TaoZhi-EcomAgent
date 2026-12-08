"""模型调用的墙钟预算：单次调用上限与整次运行的硬截止。"""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Optional


class ModelDeadlineExceeded(RuntimeError):
    """模型调用或整次运行的墙钟预算已耗尽。"""


_RUN_DEADLINE: ContextVar[Optional[float]] = ContextVar("taozhi_model_run_deadline", default=None)


@contextmanager
def model_run_budget(seconds: float) -> Iterator[None]:
    """在作用域内声明整次运行的墙钟预算。

    Args:
        seconds: 运行可用的最大秒数；非正值表示立即过期。
    """
    deadline = time.monotonic() + max(0.0, float(seconds))
    token = _RUN_DEADLINE.set(deadline)
    try:
        yield
    finally:
        _RUN_DEADLINE.reset(token)


def remaining_run_seconds() -> Optional[float]:
    """返回当前运行剩余的墙钟秒数。

    Returns:
        剩余秒数（可能为负）；未声明运行预算时返回 None。
    """
    deadline = _RUN_DEADLINE.get()
    if deadline is None:
        return None
    return deadline - time.monotonic()


def model_call_deadline(seconds: float) -> float:
    """计算本次模型调用的绝对截止时刻，单次预算与运行剩余预算取较小值。

    Args:
        seconds: 单次调用预算秒数。

    Returns:
        monotonic 绝对截止时刻。
    """
    now = time.monotonic()
    deadline = now + max(0.0, float(seconds))
    remaining = remaining_run_seconds()
    if remaining is not None:
        deadline = min(deadline, now + max(0.0, remaining))
    return deadline


def remaining_call_seconds(deadline: float) -> float:
    """返回调用截止时刻前的剩余秒数。

    Args:
        deadline: monotonic 绝对截止时刻。

    Returns:
        剩余秒数（可能为负）。
    """
    return deadline - time.monotonic()