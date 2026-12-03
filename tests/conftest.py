"""pytest 配置：确保 src 在 sys.path 中，并隔离测试数据目录。"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("ECOM_MODE", "test")

os.environ.setdefault("APP_ENV","dev")
os.environ.setdefault("AUTH_ENABLED","false")
os.environ.setdefault("API_KEY","")
os.environ.setdefault("EMBEDDING_API_KEY","")

_TMP = tempfile.mkdtemp(prefix="industry-copilot-test-")
os.environ.setdefault("DATA_DIR", str(Path(_TMP) / "data"))
os.environ.setdefault("REPORTS_DIR", str(Path(_TMP) / "reports"))
os.environ.setdefault("TRACE_DIR", str(Path(_TMP) / "traces"))
os.environ.setdefault("AUDIT_DIR", str(Path(_TMP) / "audit"))


@pytest.fixture(autouse=True)
def reset_tool_channels():
    """每个用例前后清空通道熔断与并发状态。"""
    from taozhi.core.tools.channels import reset_channels

    reset_channels()
    yield
    reset_channels()


def pytest_configure(config):
    """注册 slow 标记，声明需要调用 LLM 的端到端测试。

    Args:
        config: pytest 配置对象。
    """
    from taozhi.infrastructure.mcp.runtime import configure_default_mcp_client
    from taozhi.infrastructure.persistence.guard_store_adapter import configure_default_guard_store
    from taozhi.infrastructure.persistence.research_store_adapter import configure_default_research_store
    from taozhi.infrastructure.persistence.bi_store_adapter import configure_default_bi_store
    from taozhi.infrastructure.persistence.document_store_adapter import configure_default_document_store
    from taozhi.infrastructure.persistence.evaluation_store_adapter import configure_default_evaluation_store
    from taozhi.infrastructure.persistence.services_store_adapter import configure_default_services_store
    from taozhi.infrastructure.rag.adapters import configure_default_rag_ports

    configure_default_rag_ports()
    configure_default_mcp_client()
    configure_default_guard_store()
    configure_default_research_store()
    configure_default_bi_store()
    configure_default_document_store()
    configure_default_evaluation_store()
    configure_default_services_store()
    config.addinivalue_line("markers", "slow: 需要调用 LLM 的端到端测试")
