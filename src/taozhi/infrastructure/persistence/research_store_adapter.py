"""Research 数据端口适配器：复用现有任务、权限、检查点与任务板仓储。"""
from __future__ import annotations

from typing import Any

from taozhi.domain.interfaces.research import ResearchStore
from taozhi.infrastructure.persistence import job_repo, research_task_repo
from taozhi.infrastructure.persistence import access_repo
from taozhi.infrastructure.persistence.checkpoints import postgres_checkpointer
from taozhi.infrastructure.persistence.database import database_connection


class ResearchStoreAdapter(ResearchStore):
    """ResearchStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def checkpointer(self) -> Any:
        """返回检查点上下文。"""
        return postgres_checkpointer()

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """更新任务阶段。"""
        job_repo.update_job_stage(conn, *args, **kwargs)

    def record_research_model_call(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """记录调研模型调用。"""
        job_repo.record_research_model_call(conn, *args, **kwargs)

    def get_job_by_id(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """按任务编号读取任务。"""
        return job_repo.get_job_by_id(conn, *args, **kwargs)

    def lock_running_job(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """锁定运行中任务。"""
        return job_repo.lock_running_job(conn, *args, **kwargs)

    def complete_job(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """写入任务终态。"""
        job_repo.complete_job(conn, *args, **kwargs)

    def get_job(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取任务。"""
        return job_repo.get_job(conn, *args, **kwargs)

    def present_job(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """输出任务视图。"""
        return job_repo.present_job(conn, *args, **kwargs)

    def append_steering_to_job(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """追加中途干预。"""
        job_repo.append_steering_to_job(conn, *args, **kwargs)

    def list_research_conversation_summaries(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出调研会话摘要。"""
        return job_repo.list_research_conversation_summaries(conn, *args, **kwargs)

    def list_research_conversation_turns(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出调研会话轮次。"""
        return job_repo.list_research_conversation_turns(conn, *args, **kwargs)

    def delete_research_conversation_records(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """删除调研会话记录。"""
        job_repo.delete_research_conversation_records(conn, *args, **kwargs)

    def load_principal(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """加载主体权限。"""
        return access_repo.load_principal(conn, *args, **kwargs)

    def audit(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """写审计记录。"""
        access_repo.audit(conn, *args, **kwargs)

    def batch_sources_validity(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """批量校验来源可见性。"""
        return access_repo.batch_sources_validity(conn, *args, **kwargs)

    def create_tasks(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """创建任务板任务。"""
        return research_task_repo.create_tasks(conn, *args, **kwargs)

    def find_task(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """查找任务板任务。"""
        return research_task_repo.find_task(conn, *args, **kwargs)

    def claim_task(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """认领任务。"""
        return research_task_repo.claim_task(conn, *args, **kwargs)

    def finish_task(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """结束任务。"""
        return research_task_repo.finish_task(conn, *args, **kwargs)

    def cancel_incomplete(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """取消未完成任务。"""
        return research_task_repo.cancel_incomplete(conn, *args, **kwargs)

    def list_tasks(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出任务。"""
        return research_task_repo.list_tasks(conn, *args, **kwargs)

    def add_comment(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """添加任务评论。"""
        return research_task_repo.add_comment(conn, *args, **kwargs)

    def list_comments(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """列出任务评论。"""
        return research_task_repo.list_comments(conn, *args, **kwargs)


def configure_default_research_store() -> None:
    """配置默认 Research 数据端口。"""
    from taozhi.domain.interfaces.research import configure_research_store

    configure_research_store(ResearchStoreAdapter())