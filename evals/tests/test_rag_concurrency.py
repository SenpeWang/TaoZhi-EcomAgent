"""RAG 评测自适应并发控制器（1/2/4/8 阶梯与背压退避）单元测试。"""

from __future__ import annotations

import threading
import time

from evals.rag_eval.concurrency import (
    AdaptiveConcurrencyController,
    TaskFeedback,
    build_concurrency_ladder,
    run_adaptive_pool,
)


def test_build_concurrency_ladder_powers_of_two() -> None:
    """并发阶梯生成 2 的幂并在上限非 2 的幂时追加真实上限。"""
    assert build_concurrency_ladder(1, 8) == (1, 2, 4, 8)
    assert build_concurrency_ladder(1, 1) == (1,)
    assert build_concurrency_ladder(1, 12) == (1, 2, 4, 8, 12)


def test_adaptive_controller_step_up_and_backpressure_step_down() -> None:
    """连续成功时按 1->2->4->8 升档，遇到硬背压或长尾膨胀立即退避降档。"""
    logs: list[str] = []
    ctrl = AdaptiveConcurrencyController(
        initial=1, max_concurrency=8, sla_s=10.0, log_fn=logs.append
    )
    assert ctrl.current == 1

    for _ in range(4):
        ctrl.record(TaskFeedback(ok=True, latency_s=1.0))
    assert ctrl.current == 2

    for _ in range(4):
        ctrl.record(TaskFeedback(ok=True, latency_s=1.2))
    assert ctrl.current == 4

    for _ in range(4):
        ctrl.record(TaskFeedback(ok=True, latency_s=1.3))
    assert ctrl.current == 8

    ctrl.record(TaskFeedback(ok=False, backpressure=True, reason="http_429"))
    assert ctrl.current == 4

    ctrl.record(TaskFeedback(ok=True, latency_s=15.0))
    assert ctrl.current == 2

    for _ in range(4):
        ctrl.record(TaskFeedback(ok=True, latency_s=1.0))
    assert ctrl.current == 2

    for _ in range(4):
        ctrl.record(TaskFeedback(ok=True, latency_s=1.0))
    assert ctrl.current == 4

    stats = ctrl.stats()
    assert stats["peak"] == 8
    assert stats["backpressure_events"] == 2
    assert len(stats["transitions"]) == 6


def test_run_adaptive_pool_preserves_order_and_ramps_concurrency() -> None:
    """并发池保持输入顺序，并在窗口充足时主动拉升在途并发度。"""
    lock = threading.Lock()
    active = 0
    max_active = 0

    def worker(item: int) -> int:
        """模拟并发执行单条任务并统计最大在途并发度。"""
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return item * 10

    items = list(range(24))
    results, stats = run_adaptive_pool(
        items,
        worker,
        lambda _out: TaskFeedback(ok=True, latency_s=0.02),
        initial=2,
        max_concurrency=8,
        adaptive=True,
        sla_s=5.0,
    )
    assert results == [x * 10 for x in items]
    assert max_active >= 2
    assert stats["peak"] >= 4
    assert stats["final"] == 8
