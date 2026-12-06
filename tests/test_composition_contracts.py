"""组合根与 store 装配的显式契约测试。"""
from pathlib import Path

from taozhi.domain.interfaces.ports import (
    get_bi_store,
    get_document_store,
    get_evaluation_store,
    get_research_store,
    get_services_store,
)
from taozhi.interface.container import bootstrap_runtime

ROOT = Path(__file__).resolve().parents[1]


def test_bootstrap_runtime_is_idempotent():
    """重复初始化组合根不得重复注册或抛错。"""
    bootstrap_runtime(worker=False)
    bootstrap_runtime(worker=False)
    bootstrap_runtime(worker=True)
    bootstrap_runtime(worker=True)


def test_stores_expose_required_attributes():
    """各 store 必须显式暴露调用方实际使用的属性。"""
    bootstrap_runtime(worker=True)
    required = {
        "services": {
            "connection", "fetch_one", "access", "admin_repo", "document_repo",
            "evaluation_repo", "job_repo", "research_task_repo", "trace_repo", "es_index",
            "embedding", "semantic_cache", "blob_store", "business_gateway", "retriever",
            "audit", "load_principal", "get_job", "get_job_by_id", "update_job_stage",
            "complete_job", "lock_running_job", "present_job", "append_steering_to_job",
            "record_research_model_call", "list_research_conversation_summaries",
            "list_research_conversation_turns", "delete_research_conversation_records",
            "batch_sources_validity", "can_read_metric", "execute_metric", "jsonable_rows",
            "list_metrics", "list_published_metrics", "get_published_metric_by_id",
            "load_bi_dimensions", "get_latest_order_at", "get_published_metric_by_key",
        },
        "document": {
            "connection", "fetch_one", "access", "admin_repo", "document_repo",
            "job_repo", "ingest", "index_cache", "es_index", "embedding", "blob_store",
            "semantic_cache", "docx_html", "audit", "load_principal", "get_job",
        },
        "bi": {
            "connection", "access", "bi_repo", "metric_execution", "job_repo",
            "execute_metric", "jsonable_rows", "list_metrics", "list_published_metrics",
            "get_published_metric_by_id", "load_bi_dimensions", "can_read_metric",
        },
        "evaluation": {
            "connection", "access", "evaluation_repo", "job_repo", "evaluation_center",
            "get_job", "get_job_by_id", "update_job_stage", "complete_job", "list_ask_jobs",
        },
        "research": {
            "connection", "access", "job_repo", "research_task_repo", "research_host",
            "checkpointer", "get_job", "get_job_by_id", "append_steering_to_job",
            "list_research_conversation_summaries", "list_research_conversation_turns",
            "delete_research_conversation_records", "record_research_model_call",
        },
    }
    stores = {
        "services": get_services_store(),
        "document": get_document_store(),
        "bi": get_bi_store(),
        "evaluation": get_evaluation_store(),
        "research": get_research_store(),
    }
    for name, attrs in required.items():
        store = stores[name]
        missing = sorted(attr for attr in attrs if not hasattr(store, attr))
        assert not missing, f"{name} store 缺少属性：{missing}"


def test_composition_root_has_no_reflection():
    """组合根装配不得再用 vars()/setattr() 反射扫描模块成员。"""
    source = (ROOT / "src/taozhi/interface/container.py").read_text(encoding="utf-8")
    assert "vars(" not in source
    assert "setattr(" not in source


def test_store_binding_adapters_stay_deleted():
    """store 绑定必须内联在组合根，禁止再回流为独立适配器文件。"""
    legacy = [
        ROOT / "src/taozhi/infrastructure/persistence/store_bindings.py",
        ROOT / "src/taozhi/infrastructure/worker_runtime.py",
    ]
    assert not [path for path in legacy if path.exists()]
