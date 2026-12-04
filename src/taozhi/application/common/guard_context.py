"""任务守卫执行上下文：Worker 绑定，节点与后台线程读取。"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

from taozhi.application.common.guard import GuardStore, guard_store

_current: ContextVar[GuardStore | None] = ContextVar("guard_store", default=None)


@contextmanager
def use_guard_store(store: GuardStore) -> Iterator[None]:
    """把任务守卫绑定到当前执行上下文。"""
    token = _current.set(store)
    try:
        yield
    finally:
        _current.reset(token)


def current_guard_store() -> GuardStore:
    """返回当前执行上下文的任务守卫。"""
    store = _current.get() or guard_store()
    if store is None:
        raise RuntimeError("GuardStore 未配置；请在组合根注入")
    return store
