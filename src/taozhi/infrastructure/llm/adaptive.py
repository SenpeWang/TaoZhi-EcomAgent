"""模型调用的全局自适应并发限制器。

批次评测经常由多个子智能体同时发起模型请求；固定并发会触发 429。
这里用进程级信号量 + 限流退避：429 时降并发并全局暂停，连续成功后缓慢恢复。
"""
from __future__ import annotations

from contextlib import contextmanager
import threading
import time
from typing import Iterator, Optional

from .deadline import ModelDeadlineExceeded


class AdaptiveLimiter:
    """可动态收紧/恢复的全局并发限制器。"""

    def __init__(self, initial: int, maximum: int) -> None:
        """初始化限制器。

        Args:
            initial: 初始并发上限。
            maximum: 允许恢复到的最大并发。
        """
        self.maximum = max(1, int(maximum))
        self.limit = max(1, min(int(initial), self.maximum))
        self.active = 0
        self._successes = 0
        self._paused_until = 0.0
        self._cond = threading.Condition()

    @contextmanager
    def slot(self, timeout: Optional[float] = None) -> Iterator[None]:
        """获取一个并发槽；限流冷却期间阻塞等待，可限定最长等待时间。

        Args:
            timeout: 可选的最大等待秒数；None 表示无限等待。

        Raises:
            ModelDeadlineExceeded: 在给定等待时间内未取得并发槽。
        """
        deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while True:
                now = time.monotonic()
                if self.active < self.limit and now >= self._paused_until:
                    self.active += 1
                    break
                if deadline is not None and now >= deadline:
                    raise ModelDeadlineExceeded("等待模型并发槽超出调用预算")
                wait = 0.2 if now >= self._paused_until else min(2.0, self._paused_until - now)
                if deadline is not None:
                    wait = min(wait, max(0.001, deadline - now))
                self._cond.wait(timeout=wait)
        try:
            yield
        finally:
            with self._cond:
                self.active = max(0, self.active - 1)
                self._cond.notify_all()

    def on_rate_limit(self, retry_after: Optional[float] = None) -> None:
        """收到限流时降低并发并设置全局退避窗口。"""
        with self._cond:
            self.limit = max(1, self.limit - 1)
            wait = 5.0 if retry_after is None else max(1.0, min(float(retry_after), 30.0))
            self._paused_until = max(self._paused_until, time.monotonic() + wait)
            self._successes = 0
            self._cond.notify_all()

    def on_success(self) -> None:
        """连续成功后逐步恢复并发，避免一次性冲高。"""
        with self._cond:
            self._successes += 1
            threshold = max(8, self.limit * 8)
            if self._successes >= threshold and self.limit < self.maximum:
                self.limit += 1
                self._successes = 0
                self._cond.notify_all()

    def reset(self) -> None:
        """重置状态，供测试与进程内重跑使用。"""
        with self._cond:
            self.limit = 1
            self.active = 0
            self._successes = 0
            self._paused_until = 0.0
            self._cond.notify_all()


_GLOBAL_LIMITER: Optional[AdaptiveLimiter] = None
_LIMITER_LOCK = threading.Lock()


def get_adaptive_limiter(maximum: int) -> AdaptiveLimiter:
    """返回进程级限制器；初始并发控制在 2，避免开跑即触发限流。"""
    global _GLOBAL_LIMITER
    with _LIMITER_LOCK:
        if _GLOBAL_LIMITER is None:
            _GLOBAL_LIMITER = AdaptiveLimiter(initial=1, maximum=maximum)
        return _GLOBAL_LIMITER


def reset_adaptive_limiter() -> None:
    """重置全局限制器。"""
    global _GLOBAL_LIMITER
    with _LIMITER_LOCK:
        _GLOBAL_LIMITER = None