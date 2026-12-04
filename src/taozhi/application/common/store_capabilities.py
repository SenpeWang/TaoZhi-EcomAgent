"""Store 能力契约：连接、任务生命周期与权限校验。"""
from __future__ import annotations

from typing import Any, Protocol


class ConnectionStore(Protocol):
    """数据库事务能力。"""

    def connection(self) -> Any:
        """返回事务上下文。"""
        ...


class JobLifecycleStore(Protocol):
    """任务读取与阶段推进能力。"""

    def get_job_by_id(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取任务。"""
        ...

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """推进阶段。"""
        ...


class AccessStore(Protocol):
    """主体与来源权限能力。"""

    def load_principal(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """加载主体。"""
        ...

    def sources_valid(self, conn: Any, *args: Any, **kwargs: Any) -> bool:
        """校验来源。"""
        ...
