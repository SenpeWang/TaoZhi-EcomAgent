"""自适应并发限制器的单元测试。"""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

from taozhi.infrastructure.llm.adaptive import AdaptiveLimiter


def test_rate_limit_reduces_concurrency_and_pauses():
    """429 后并发必须下降，且所有槽在退避窗口内阻塞。"""
    limiter = AdaptiveLimiter(initial=3, maximum=6)
    limiter.on_rate_limit(0.2)
    assert limiter.limit == 2
    observed = []
    def worker():
        """获取槽并记录进入时刻。"""
        with limiter.slot():
            observed.append(time.monotonic())
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: worker(), range(2)))
    assert min(observed) - start >= 0.15


def test_success_recovers_concurrency_slowly():
    """连续成功后并发按阈值恢复，不一次性冲高。"""
    limiter = AdaptiveLimiter(initial=2, maximum=4)
    for _ in range(16):
        limiter.on_success()
    assert limiter.limit == 3
    for _ in range(24):
        limiter.on_success()
    assert limiter.limit == 4


def test_max_concurrency_is_never_exceeded():
    """并发槽数量不得超过当前限制。"""
    limiter = AdaptiveLimiter(initial=2, maximum=2)
    active = 0
    peak = 0
    lock = threading.Lock()
    def worker():
        """占用槽并更新峰值。"""
        nonlocal active, peak
        with limiter.slot():
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: worker(), range(8)))
    assert peak <= 2