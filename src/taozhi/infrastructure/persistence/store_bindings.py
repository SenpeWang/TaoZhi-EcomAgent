"""Store composition adapters: 任务/资料/指标/守卫/评测/调研的组合根绑定。"""
from __future__ import annotations

from typing import Any

from types import SimpleNamespace

from taozhi.domain.interfaces.services import ServicesStore, configure_services_store
from taozhi.infrastructure.knowledge import es_index
from taozhi.infrastructure.knowledge.embedding import available as embedding_available
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import (
    access_repo,
    admin_repo,
    document_repo,
    evaluation_repo,
    job_repo,
    research_task_repo,
    trace_repo,
)
from taozhi.infrastructure.persistence.database import database_connection


class ServicesStoreAdapter(ServicesStore):
    """服务层粗粒度数据端口适配器。"""

    def __init__(self) -> None:
        self.admin_repo = admin_repo
        self.document_repo = document_repo
        self.job_repo = job_repo
        self.evaluation_repo = evaluation_repo
        self.research_task_repo = research_task_repo
        self.trace_repo = trace_repo
        self.access = access_repo
        self.es_index = es_index
        self.embedding = type("Embedding", (), {"available": staticmethod(embedding_available)})
        self.semantic_cache = get_semantic_cache
        self.blob_store = get_blob_store()

    @property
    def business_gateway(self) -> Any:
        """延迟加载业务网关，避免 HTTP 启动装配引入执行模块。"""
        from taozhi.infrastructure.business_gateway import lookup
        return SimpleNamespace(lookup=lookup)

    @property
    def retriever(self) -> Any:
        """延迟加载知识检索器。"""
        from taozhi.infrastructure.knowledge.retriever import search_documents
        return SimpleNamespace(search_documents=search_documents)

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()


def configure_default_services_store() -> None:
    """配置默认服务层数据端口。"""
    configure_services_store(ServicesStoreAdapter())



from typing import Any

from taozhi.domain.interfaces.document_store import DocumentStore, configure_document_store
from taozhi.infrastructure.knowledge import es_index, index_cache, ingest
from taozhi.infrastructure.knowledge.docx_html import render_docx_html
from taozhi.infrastructure.knowledge.embedding import to_vector
from taozhi.infrastructure.knowledge.semantic_cache import get_semantic_cache
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import access_repo, admin_repo, document_repo, job_repo
from taozhi.infrastructure.persistence.database import database_connection


class DocumentStoreAdapter(DocumentStore):
    """DocumentStore 的 PostgreSQL/知识基础设施适配器。"""

    def __init__(self) -> None:
        self.index_cache = index_cache
        self.ingest = ingest
        self.es_index = es_index
        self.access = access_repo
        self.admin_repo = admin_repo
        self.document_repo = document_repo
        self.job_repo = job_repo
        self.embedding = type("Embedding", (), {"to_vector": staticmethod(to_vector)})
        self.docx_html = type("DocxHtml", (), {"render_docx_html": staticmethod(render_docx_html)})
        self.semantic_cache = get_semantic_cache
        self.blob_store = get_blob_store()

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()


def configure_default_document_store() -> None:
    """配置默认文档数据端口。"""
    configure_document_store(DocumentStoreAdapter())



from typing import Any

from taozhi.domain.interfaces.bi import BiStore, configure_bi_store
from taozhi.infrastructure.persistence import bi_repo, job_repo, metric_execution
from taozhi.infrastructure.persistence.access_repo import batch_sources_validity, can_read_metric
from taozhi.infrastructure.persistence.database import database_connection


class BiStoreAdapter(BiStore):
    """BiStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def get_latest_order_at(self, conn: Any, tenant_id: str) -> Any:
        """返回最新订单时间。"""
        return bi_repo.get_latest_order_at(conn, tenant_id)

    def get_published_metric_by_key(self, conn: Any, tenant_id: str, key: str) -> Any:
        """按指标键读取已发布指标。"""
        return bi_repo.get_published_metric_by_key(conn, tenant_id, key)

    def get_published_metric_by_id(self, conn: Any, tenant_id: str, metric_id: str) -> Any:
        """按指标编号读取已发布指标。"""
        return bi_repo.get_published_metric_by_id(conn, tenant_id, metric_id)

    def list_published_metrics(self, conn: Any, tenant_id: str) -> Any:
        """列出已发布指标。"""
        return bi_repo.list_published_metrics(conn, tenant_id)

    def load_bi_dimensions(self, conn: Any, tenant_id: str) -> Any:
        """加载 BI 维度。"""
        return bi_repo.load_bi_dimensions(conn, tenant_id)

    def can_read_metric(self, conn: Any, principal: Any, metric: Any) -> bool:
        """校验指标读取权限。"""
        return bool(can_read_metric(conn, principal, metric))

    def batch_sources_validity(self, conn: Any, principal: Any, sources: Any) -> Any:
        """批量校验来源可见性。"""
        return batch_sources_validity(conn, principal, sources)

    def execute_metric(self, conn: Any, principal: Any, metric: Any, intent: Any) -> Any:
        """执行受控指标查询。"""
        return metric_execution.execute_metric(conn, principal, metric, intent)

    def jsonable_rows(self, rows: Any) -> Any:
        """转换 JSON 可序列化行。"""
        return metric_execution.jsonable_rows(rows)

    def list_metrics(self, conn: Any, tenant_id: str) -> Any:
        """列出指标元数据。"""
        return metric_execution.list_metrics(conn, tenant_id)

    def list_ask_jobs(self, conn: Any, tenant_id: str) -> Any:
        """列出问答任务。"""
        return job_repo.list_ask_jobs(conn, tenant_id)


def configure_default_bi_store() -> None:
    """配置默认 BI 数据端口。"""
    configure_bi_store(BiStoreAdapter())



from typing import Any

from taozhi.domain.interfaces.guard import GuardStore, configure_guard_store
from taozhi.infrastructure.persistence.access_repo import load_principal, sources_valid
from taozhi.infrastructure.persistence.database import database_connection
from taozhi.infrastructure.persistence.job_repo import get_job_by_id, update_job_stage


class GuardStoreAdapter(GuardStore):
    """GuardStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def get_job_by_id(self, conn: Any, job_id: str) -> Any:
        """读取任务。"""
        return get_job_by_id(conn, job_id)

    def load_principal(self, conn: Any, user_id: str) -> Any:
        """加载主体权限。"""
        return load_principal(conn, user_id)

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """推进任务阶段。"""
        update_job_stage(conn, *args, **kwargs)

    def sources_valid(self, conn: Any, principal: Any, sources: Any, external: bool = False) -> bool:
        """校验来源可见性。"""
        return bool(sources_valid(conn, principal, sources, external=external))


def configure_default_guard_store() -> None:
    """配置默认任务守卫端口。"""
    configure_guard_store(GuardStoreAdapter())



from typing import Any

from taozhi.domain.interfaces.evaluation_store import EvaluationStore, configure_evaluation_store
from taozhi.infrastructure.persistence import evaluation_repo, job_repo
from taozhi.infrastructure.persistence.database import database_connection


class EvaluationStoreAdapter(EvaluationStore):
    """EvaluationStore 的 PostgreSQL 适配器。"""

    def connection(self) -> Any:
        """返回数据库事务上下文。"""
        return database_connection()

    def dataset_snapshot_row(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取快照元信息。"""
        return evaluation_repo.dataset_snapshot_row(conn, *args, **kwargs)

    def dataset_snapshot_cases(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取快照用例。"""
        return evaluation_repo.dataset_snapshot_cases(conn, *args, **kwargs)

    def dataset_version_rows(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取版本下数据集。"""
        return evaluation_repo.dataset_version_rows(conn, *args, **kwargs)

    def dataset_snapshot_by_bundle(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """按摘要查快照。"""
        return evaluation_repo.dataset_snapshot_by_bundle(conn, *args, **kwargs)

    def insert_dataset_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写入快照。"""
        return evaluation_repo.insert_dataset_snapshot(conn, *args, **kwargs)

    def insert_dataset_snapshot_cases(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写入快照用例。"""
        return evaluation_repo.insert_dataset_snapshot_cases(conn, *args, **kwargs)

    def next_run_seq(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """分配批次序号。"""
        return evaluation_repo.next_run_seq(conn, *args, **kwargs)

    def runs_missing_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """查询缺少快照的批次。"""
        return evaluation_repo.runs_missing_snapshot(conn, *args, **kwargs)

    def dataset_row(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取数据集。"""
        return evaluation_repo.dataset_row(conn, *args, **kwargs)

    def set_run_snapshot(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """绑定批次快照。"""
        return evaluation_repo.set_run_snapshot(conn, *args, **kwargs)

    def insert_audit_log(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """写审计日志。"""
        return evaluation_repo.insert_audit_log(conn, *args, **kwargs)

    def update_job_stage(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """更新任务阶段。"""
        job_repo.update_job_stage(conn, *args, **kwargs)

    def get_job_by_id(self, conn: Any, *args: Any, **kwargs: Any) -> Any:
        """读取任务。"""
        return job_repo.get_job_by_id(conn, *args, **kwargs)

    def complete_job(self, conn: Any, *args: Any, **kwargs: Any) -> None:
        """写入任务终态。"""
        job_repo.complete_job(conn, *args, **kwargs)


def configure_default_evaluation_store() -> None:
    """配置默认评测数据端口。"""
    configure_evaluation_store(EvaluationStoreAdapter())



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
