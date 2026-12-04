"""Research 任务持久化端口：任务、会话、权限、检查点与任务板。"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .store_capabilities import JobCompleteStore, ConnectionStore, JobLifecycleStore, AccessStore


@runtime_checkable
class ResearchStore(ConnectionStore, JobLifecycleStore, JobCompleteStore, AccessStore, Protocol):
    """调研任务、任务板与会话数据端口。"""


    def checkpointer(self) -> Any:
        """返回检查点上下文。"""
        ...


    def record_research_model_call(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """记录调研模型调用。"""
        ...


    def lock_running_job(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """锁定运行中任务。"""
        ...


    def get_job(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取任务。"""
        ...

    def present_job(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """输出任务视图。"""
        ...

    def append_steering_to_job(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """追加中途干预。"""
        ...

    def list_research_conversation_summaries(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出调研会话摘要。"""
        ...

    def list_research_conversation_turns(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出调研会话轮次。"""
        ...

    def delete_research_conversation_records(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """删除调研会话记录。"""
        ...


    def audit(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """写审计记录。"""
        ...

    def batch_sources_validity(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """批量校验来源可见性。"""
        ...

    def create_tasks(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """创建任务板任务。"""
        ...

    def find_task(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """查找任务板任务。"""
        ...

    def claim_task(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """认领任务。"""
        ...

    def finish_task(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """结束任务。"""
        ...

    def cancel_incomplete(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """取消未完成任务。"""
        ...

    def list_tasks(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出任务。"""
        ...

    def add_comment(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """添加任务评论。"""
        ...

    def list_comments(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出任务评论。"""
        ...

_store: ResearchStore | None = None


def configure_research_store(store: ResearchStore) -> None:
    """由组合根注入 Research 数据端口。"""
    global _store
    _store = store


def get_research_store() -> ResearchStore:
    """返回已配置的 Research 数据端口。"""
    if _store is None:
        raise RuntimeError("Research store 未配置；请在组合根调用 configure_research_store")
    return _store
