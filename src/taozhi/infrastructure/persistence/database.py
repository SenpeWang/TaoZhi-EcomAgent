"""PostgreSQL 连接池与可重入事务上下文管理器。

使用 ``psycopg_pool.ConnectionPool`` 复用连接，并通过 ``contextvars``
在嵌套调用 ``database_connection()`` 时打开保存点（SAVEPOINT）复用外层同一连接，
杜绝多处建连开销与嵌套事务死锁。
"""

from __future__ import annotations

import atexit
import contextvars
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from taozhi.config import load_config
from taozhi.domain.text_guard import strip_invalid_text

_LOG = logging.getLogger(__name__)
_POOL_LOCK = threading.Lock()
_POOLS: dict[tuple[str, bool, bool], ConnectionPool] = {}
_ACTIVE_CONN: contextvars.ContextVar[psycopg.Connection | None] = contextvars.ContextVar(
    "taozhi_active_conn", default=None
)


def _configure_connection(conn: psycopg.Connection) -> None:
    """初始化新建立的数据库连接，注册 pgvector 向量编解码扩展。"""
    try:
        from pgvector.psycopg import register_vector

        register_vector(conn)
    except Exception as exc:
        _LOG.debug("pgvector 扩展注册跳过（退化为文本协议）: %s", exc)


def _get_pool(dsn: str, *, autocommit: bool = False, dict_rows: bool = True) -> ConnectionPool:
    """按 (DSN, autocommit, dict_rows) 懒加载并复用线程安全连接池。"""
    key = (dsn, autocommit, dict_rows)
    with _POOL_LOCK:
        pool = _POOLS.get(key)
        if pool is None or pool.closed:
            kwargs: dict[str, Any] = {
                "connect_timeout": 8,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
                "options": "-c lock_timeout=5000 -c idle_in_transaction_session_timeout=30000",
            }
            if dict_rows:
                kwargs["row_factory"] = dict_row
            if autocommit:
                kwargs["autocommit"] = True
                kwargs["prepare_threshold"] = 0
            worker_n = max(1, int(load_config().worker_concurrency))
            pool_max_size = (
                max(12, worker_n * 2) if (autocommit or not dict_rows) else max(16, worker_n * 3)
            )
            pool = ConnectionPool(
                dsn,
                min_size=0 if (autocommit or not dict_rows) else 1,
                max_size=pool_max_size,
                timeout=8.0,
                max_idle=300.0,
                max_lifetime=1800.0,
                check=ConnectionPool.check_connection,
                kwargs=kwargs,
                configure=_configure_connection,
                open=True,
            )
            _POOLS[key] = pool
        return pool


def close_pools() -> None:
    """关闭进程内缓存的所有数据库连接池。"""
    with _POOL_LOCK:
        for pool in list(_POOLS.values()):
            try:
                pool.close()
            except Exception as exc:
                _LOG.debug("关闭连接池异常: %s", exc)
        _POOLS.clear()


atexit.register(close_pools)


@contextmanager
def database_connection() -> Iterator[psycopg.Connection]:
    """获取可重入的事务数据库连接；嵌套调用时复用外层连接与保存点。

    Yields:
        绑定 ``dict_row`` 行工厂与事务保护的 PostgreSQL 连接实例。
    """
    outer = _ACTIVE_CONN.get()
    if outer is not None and not outer.closed:
        with outer.transaction():
            yield outer
        return

    pool = _get_pool(load_config().dsn)
    with pool.connection() as conn:
        token = _ACTIVE_CONN.set(conn)
        try:
            with conn.transaction():
                yield conn
        finally:
            _ACTIVE_CONN.reset(token)


@contextmanager
def autocommit_connection(dsn: str | None = None) -> Iterator[psycopg.Connection]:
    """从连接池借用自动提交模式连接（供 LangGraph PostgresSaver 检查点复用）。"""
    pool = _get_pool(dsn or load_config().dsn, autocommit=True)
    with pool.connection() as conn:
        yield conn


@contextmanager
def readonly_connection(*, statement_timeout_ms: int = 5000) -> Iterator[psycopg.Connection]:
    """从连接池借用强制只读且带语句超时的元组行连接（供受控语义层查询复用）。"""
    pool = _get_pool(load_config().dsn, autocommit=False, dict_rows=False)
    timeout_ms = max(100, int(statement_timeout_ms))
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(f"SET LOCAL statement_timeout={timeout_ms}")
            yield conn


def fetch_one(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    """执行只读查询并返回首行字典（无结果返回 None）。"""
    return conn.execute(sql, params).fetchone()


def fetch_all(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """执行只读查询并返回全部结果字典列表。"""
    return conn.execute(sql, params).fetchall()


def ping(conn: Any) -> None:
    """在已建立的数据库连接上执行一次最轻量探活查询。

    Args:
        conn: 数据库连接。

    Raises:
        psycopg.Error: 连接不可用或查询失败时由驱动抛出。
    """
    conn.execute("SELECT 1")


def probe(dsn: str) -> None:
    """以短连接超时新建一次连接并执行探活，用于启动前的依赖就绪探测。

    Args:
        dsn: PostgreSQL 连接串。

    Raises:
        psycopg.Error: 无法连接或探活查询失败时抛出。
    """
    with psycopg.connect(dsn, connect_timeout=3) as conn:
        ping(conn)


def as_jsonb(value: Any) -> Jsonb:
    """将 Python 对象清洗非法字符后包装为 psycopg JSONB 参数适配器。"""
    return Jsonb(strip_invalid_text(value))
