"""RAG 评测自适应并发控制器（2 的幂阶梯 1/2/4/8 升降档与背压退避）。

按固定 2 的幂阶梯在安全区间内动态探测系统最佳并发度：
- 起步保守（默认 2，确保冷启动与鉴权会话稳定）；
- 连续干净完成（无 429/超时/基础设施失败且时延平稳）达阈值后逐档升档（1 -> 2 -> 4 -> 8）；
- 一旦触发硬背压（限流/队列满/登录或基础设施异常）或 P95 级别长尾抖动，立即退避一档
  （8 -> 4 -> 2 -> 1）并进入冷却窗口，防止级联拥塞。
"""

from __future__ import annotations

import math
import statistics
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")
R = TypeVar("R")


def build_concurrency_ladder(min_concurrency: int = 1, max_concurrency: int = 8) -> tuple[int, ...]:
    """生成 ``[min_concurrency, max_concurrency]`` 区间内的 2 的幂并发阶梯。

    Args:
        min_concurrency: 允许的最小并发档位，至少为 1。
        max_concurrency: 允许的最大并发上限，至少为 ``min_concurrency``。

    Returns:
        升序去重的整数并发档位元组（例如 ``(1, 2, 4, 8)``）。
    """
    low = max(1, int(min_concurrency))
    high = max(low, int(max_concurrency))
    levels: list[int] = []
    step = 1
    while step <= high:
        if step >= low:
            levels.append(step)
        step *= 2
    if low not in levels:
        levels.insert(0, low)
    if high not in levels:
        levels.append(high)
    return tuple(sorted(set(levels)))


@dataclass(frozen=True)
class TaskFeedback:
    """单个并发任务的完成反馈信号。"""

    ok: bool
    backpressure: bool = False
    latency_s: float | None = None
    reason: str = ""


class AdaptiveConcurrencyController:
    """支持 AIMD 式 2 的幂升降档的线程安全并发度控制器。"""

    def __init__(
        self,
        *,
        min_concurrency: int = 1,
        max_concurrency: int = 8,
        initial: int | None = None,
        sla_s: float = 30.0,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self._levels = build_concurrency_ladder(min_concurrency, max_concurrency)
        start_val = (
            min(2, self._levels[-1]) if initial is None else max(self._levels[0], int(initial))
        )
        idx = 0
        for pos, val in enumerate(self._levels):
            if val <= start_val:
                idx = pos
        self._idx = idx
        self._initial = self._levels[idx]
        self._peak = self._initial
        self._sla_s = max(1.0, float(sla_s))
        self._log = log_fn or print
        self._lock = threading.Lock()
        self._clean_streak = 0
        self._cooldown = 0
        self._completed = 0
        self._backpressure_events = 0
        self._clean_latencies: list[float] = []
        self._transitions: list[dict[str, Any]] = []

    @property
    def current(self) -> int:
        """返回当前目标并发档位。"""
        with self._lock:
            return self._levels[self._idx]

    @property
    def levels(self) -> tuple[int, ...]:
        """返回本次允许的完整并发阶梯。"""
        return self._levels

    def _is_latency_spike(self, latency_s: float | None) -> bool:
        """判断当前任务时延是否相对基线发生严重长尾膨胀。"""
        if latency_s is None or not math.isfinite(latency_s):
            return False
        if len(self._clean_latencies) < 4:
            return False
        median_lat = statistics.median(self._clean_latencies)
        spike_limit = max(self._sla_s, median_lat * 2.5)
        return float(latency_s) > spike_limit

    def record(self, feedback: TaskFeedback) -> int:
        """根据任务反馈更新并发档位并返回更新后的目标并发数。"""
        message = ""
        with self._lock:
            self._completed += 1
            old = self._levels[self._idx]
            spike = self._is_latency_spike(feedback.latency_s)
            if feedback.backpressure or spike:
                self._backpressure_events += 1
                self._clean_streak = 0
                reason = (
                    feedback.reason or "backpressure"
                    if feedback.backpressure
                    else f"latency_spike({feedback.latency_s:.1f}s)"
                )
                if self._idx > 0:
                    self._idx -= 1
                    new_level = self._levels[self._idx]
                    self._cooldown = max(4, new_level * 2)
                    self._transitions.append(
                        {"step": self._completed, "from": old, "to": new_level, "reason": reason}
                    )
                    message = f"[eval] 自适应并发降档: {old} -> {new_level} (reason={reason})"
                else:
                    self._cooldown = max(4, old * 2)
                current_level = self._levels[self._idx]
            elif feedback.ok:
                if (
                    feedback.latency_s is not None
                    and math.isfinite(feedback.latency_s)
                    and feedback.latency_s > 0
                ):
                    self._clean_latencies.append(float(feedback.latency_s))
                    if len(self._clean_latencies) > 32:
                        self._clean_latencies.pop(0)
                if self._cooldown > 0:
                    self._cooldown -= 1
                else:
                    self._clean_streak += 1
                    promote_threshold = max(4, old)
                    if self._clean_streak >= promote_threshold and self._idx + 1 < len(
                        self._levels
                    ):
                        self._idx += 1
                        self._clean_streak = 0
                        new_level = self._levels[self._idx]
                        self._peak = max(self._peak, new_level)
                        self._transitions.append(
                            {
                                "step": self._completed,
                                "from": old,
                                "to": new_level,
                                "reason": f"clean_streak({promote_threshold})",
                            }
                        )
                        message = f"[eval] 自适应并发升档: {old} -> {new_level}"
                current_level = self._levels[self._idx]
            else:
                self._clean_streak = 0
                current_level = self._levels[self._idx]

        if message:
            self._log(message)
        return current_level

    def stats(self, *, mode: str = "adaptive") -> dict[str, Any]:
        """导出并发运行期统计快照与升降档轨迹。"""
        with self._lock:
            return {
                "mode": mode,
                "levels": list(self._levels),
                "initial": self._initial,
                "peak": self._peak,
                "final": self._levels[self._idx],
                "completed": self._completed,
                "backpressure_events": self._backpressure_events,
                "transitions": list(self._transitions),
            }


def run_adaptive_pool(
    items: Sequence[T],
    worker_fn: Callable[[T], R],
    outcome_fn: Callable[[R], TaskFeedback],
    *,
    initial: int | None = None,
    max_concurrency: int = 8,
    min_concurrency: int = 1,
    adaptive: bool = True,
    sla_s: float = 30.0,
    on_result: Callable[[int, T, R], None] | None = None,
) -> tuple[list[R], dict[str, Any]]:
    """按自适应 2 的幂窗口调度并执行任务列表，并保持原输入顺序返回全部结果。

    Args:
        items: 待执行任务序列。
        worker_fn: 单个任务的执行回调。
        outcome_fn: 从单条返回值提取成功与背压状态的评估器。
        initial: 初始并发档位；开启自适应且缺省时从 ``min(2, max_concurrency)`` 起步。
        max_concurrency: 允许的最高并发线程数。
        min_concurrency: 允许的最低并发档位。
        adaptive: 是否启用自动升降档；False 时固定在初始并发执行。
        sla_s: 延迟异常触发降档的软阈值（秒）。
        on_result: 每完成一条任务时回调 ``(index, item, result)``。

    Returns:
        ``(按原序排列的结果列表, 并发控制统计快照)``。
    """
    total = len(items)
    if total == 0:
        controller = AdaptiveConcurrencyController(
            min_concurrency=min_concurrency,
            max_concurrency=max_concurrency,
            initial=initial,
            sla_s=sla_s,
        )
        return [], controller.stats(mode="adaptive" if adaptive else "fixed")

    effective_max = max(1, int(max_concurrency))
    controller = AdaptiveConcurrencyController(
        min_concurrency=min_concurrency if adaptive else effective_max,
        max_concurrency=effective_max,
        initial=(effective_max if not adaptive else initial),
        sla_s=sla_s,
    )
    results: list[Any] = [None] * total
    next_idx = 0
    in_flight: dict[Future[R], int] = {}

    with ThreadPoolExecutor(max_workers=effective_max) as pool:
        while next_idx < total or in_flight:
            target = controller.current if adaptive else effective_max
            while next_idx < total and len(in_flight) < target:
                fut = pool.submit(worker_fn, items[next_idx])
                in_flight[fut] = next_idx
                next_idx += 1
            if not in_flight:
                continue
            done_futs, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
            for fut in done_futs:
                idx = in_flight.pop(fut)
                res = fut.result()
                results[idx] = res
                if adaptive:
                    controller.record(outcome_fn(res))
                if on_result is not None:
                    on_result(idx, items[idx], res)

    return results, controller.stats(mode="adaptive" if adaptive else "fixed")
