"""Store 能力片段：供粗粒度数据端口复用。"""
from __future__ import annotations

from typing import Any, Protocol

class ConnectionStore(Protocol):
    """提供数据库事务上下文。"""

    def connection(self) -> Any:
        """返回事务上下文。"""
        ...


class JobLifecycleStore(Protocol):
    """任务生命周期读写。"""

    def get_job_by_id(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取任务。"""
        ...

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """推进阶段。"""
        ...


class JobCompleteStore(Protocol):
    """任务终态写入。"""

    def complete_job(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """完成任务。"""
        ...


class AccessStore(Protocol):
    """主体与来源权限校验。"""

    def load_principal(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """加载主体。"""
        ...

    def sources_valid(self, conn: Any, *args: Any, **kwargs: Any) -> bool:
        """校验来源。"""
        ...
