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
    """各 store 必须显式暴露自身域所需的端口，不得再通过扁平兼容袋跨区泄漏。"""
    bootstrap_runtime(worker=True)
    required = {
        "services": {
            "connection",
            "access",
            "admin_repo",
            "auth_repo",
            "document_repo",
            "job_repo",
            "research_task_repo",
            "trace_repo",
            "es_index",
            "embedding",
            "semantic_cache",
            "blob_store",
            "business_gateway",
            "retriever",
        },
        "document": {
            "connection",
            "access",
            "admin_repo",
            "document_repo",
            "job_repo",
            "ingest",
            "index_cache",
            "es_index",
            "embedding",
            "blob_store",
            "semantic_cache",
            "docx_html",
        },
        "bi": {
            "connection",
            "access",
            "bi_repo",
            "metric_execution",
            "job_repo",
        },
        "evaluation": {
            "connection",
            "access",
            "eval_dataset_repo",
            "eval_run_repo",
            "eval_profile_repo",
            "job_repo",
            "blob_store",
            "evaluation_center",
        },
        "research": {
            "connection",
            "access",
            "job_repo",
            "research_task_repo",
            "research_host",
            "checkpointer",
        },
    }
    forbidden_flat = {
        "fetch_one",
        "complete_job",
        "get_job",
        "get_job_by_id",
        "lock_running_job",
        "present_job",
        "update_job_stage",
        "audit",
        "sources_valid",
        "batch_sources_validity",
        "can_read_metric",
        "load_principal",
        "execute_metric",
        "jsonable_rows",
        "list_metrics",
        "list_published_metrics",
        "get_published_metric_by_id",
        "load_bi_dimensions",
        "get_latest_order_at",
        "get_published_metric_by_key",
        "list_ask_jobs",
        "dataset_row",
        "dataset_snapshot_row",
        "dataset_snapshot_cases",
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
        leaked = sorted(attr for attr in forbidden_flat if hasattr(store, attr))
        assert not leaked, f"{name} store 仍泄漏扁平兼容键：{leaked}"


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
