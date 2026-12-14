"""工具执行上下文绑定与 Mission 单飞去重缓存（Domain Layer，纯标准库实现）。"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from taozhi.domain.tool_result import ToolOutcome

_TOOL_PRINCIPAL: ContextVar[Any] = ContextVar("taozhi_tool_principal", default=None)
_ACTIVE_WORKSPACE_ROOT: ContextVar[Path | None] = ContextVar(
    "taozhi_active_workspace_root", default=None
)
_ACTIVE_TOOL_CACHE: ContextVar[MissionToolCache | None] = ContextVar(
    "taozhi_mission_tool_cache", default=None
)


@contextmanager
def use_tool_principal(principal: Any) -> Iterator[None]:
    """在当前执行上下文绑定受控工具调用主体权限。"""
    token = _TOOL_PRINCIPAL.set(principal)
    try:
        yield
    finally:
        _TOOL_PRINCIPAL.reset(token)


def current_tool_principal() -> Any:
    """读取当前上下文绑定的工具调用主体；未绑定时返回 None。"""
    return _TOOL_PRINCIPAL.get()


@contextmanager
def use_workspace_root(root: Path | None) -> Iterator[None]:
    """在当前执行上下文绑定 Mission 级共享工作区根目录。"""
    token = _ACTIVE_WORKSPACE_ROOT.set(root.resolve() if root is not None else None)
    try:
        yield
    finally:
        _ACTIVE_WORKSPACE_ROOT.reset(token)


def current_workspace_root() -> Path | None:
    """读取当前上下文绑定的工作区根目录。"""
    return _ACTIVE_WORKSPACE_ROOT.get()


class MissionToolCache:
    """线程安全的单次调研 Mission 级工具单飞去重缓存。"""

    def __init__(self) -> None:
        """初始化互斥锁、缓存条目表与单飞等待事件映射。"""
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, ToolOutcome]] = {}
        self._inflight: dict[str, threading.Event] = {}

    @staticmethod
    def build_key(tenant_id: str, user_id: str, tool_name: str, arguments: dict[str, Any]) -> str:
        """按租户、用户、工具名与规范化参数生成缓存键。"""
        canonical = json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return f"{tenant_id}:{user_id}:{tool_name}:{digest}"

    def _sweep_expired_unlocked(self, now: float) -> None:
        """清理已过期的缓存键以防止长期运行内存增长。"""
        expired = [k for k, (expires_at, _) in self._entries.items() if now > expires_at]
        for k in expired:
            self._entries.pop(k, None)

    def get_or_acquire(
        self,
        key: str,
        *,
        timeout: float = 30.0,
        cancel_event: threading.Event | None = None,
    ) -> tuple[ToolOutcome | None, bool]:
        """命中未过期缓存直接返回；否则竞争单飞占位锁防止并发重复采集。"""
        deadline = time.monotonic() + max(0.5, float(timeout))
        while True:
            with self._lock:
                now = time.monotonic()
                if len(self._entries) > 128:
                    self._sweep_expired_unlocked(now)
                cached = self._entries.get(key)
                if cached is not None:
                    expires_at, outcome = cached
                    if now <= expires_at:
                        return outcome, True
                    self._entries.pop(key, None)
                event = self._inflight.get(key)
                if event is None:
                    self._inflight[key] = threading.Event()
                    return None, False
            if cancel_event is not None and cancel_event.is_set():
                return None, False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, False
            event.wait(timeout=min(remaining, 1.0))

    def complete(self, key: str, outcome: ToolOutcome, ttl_seconds: int) -> None:
        """写入有效缓存并唤醒同键并发等待方。"""
        with self._lock:
            if outcome.status in ("ok", "empty") and ttl_seconds > 0:
                self._entries[key] = (time.monotonic() + float(ttl_seconds), outcome)
            event = self._inflight.pop(key, None)
        if event is not None:
            event.set()

    def abort(self, key: str) -> None:
        """异常路径释放单飞占位锁。"""
        with self._lock:
            event = self._inflight.pop(key, None)
        if event is not None:
            event.set()

    def clear(self) -> None:
        """清理本次 Mission 的工具缓存并唤醒可能尚未释放的等待事件。"""
        with self._lock:
            events = list(self._inflight.values())
            self._inflight.clear()
            self._entries.clear()
        for event in events:
            event.set()


@contextmanager
def use_mission_tool_cache(cache: MissionToolCache | None = None) -> Iterator[MissionToolCache]:
    """在当前调研任务上下文绑定共享单飞工具缓存。"""
    instance = cache or MissionToolCache()
    token = _ACTIVE_TOOL_CACHE.set(instance)
    try:
        yield instance
    finally:
        _ACTIVE_TOOL_CACHE.reset(token)


def current_mission_tool_cache() -> MissionToolCache | None:
    """读取当前上下文绑定的 Mission 单飞工具缓存。"""
    return _ACTIVE_TOOL_CACHE.get()
