"""pytest 配置：确保 src 在 sys.path 中，并隔离测试数据目录。"""

import os
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from taozhi.interface.container import bootstrap_runtime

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
os.environ.setdefault("ECOM_MEMORY_DIR", str(Path(_TMP) / "memory"))


def fake_model_runtime(mock_llm: Any) -> Any:
    """构造研究链路模型运行期桩。

    Args:
        mock_llm: 替身模型客户端。

    Returns:
        与 ModelRuntime 契约同形状的运行期桩。
    """
    from contextlib import nullcontext
    from types import SimpleNamespace

    return SimpleNamespace(
        client=lambda **_: nullcontext(mock_llm),
        route_audit_scope=lambda **_: nullcontext(
            SimpleNamespace(snapshot=lambda: [], last_active_endpoint="")
        ),
    )


@pytest.fixture
def research_llm():
    """替换研究链路的模型运行期端口为替身，供各研究测试复用。

    Returns:
        上下文管理器工厂：接收替身模型客户端，替换编排、子智能体与速答模块
        的 get_model_runtime；reporter=False 时保留真实报告客户端的流式装配。
    """

    @contextmanager
    def patch_research_llm(mock_llm: Any, *, reporter: bool = True):
        """在 with 块内替换研究链路的模型运行期端口。

        Args:
            mock_llm: 替身模型客户端。
            reporter: 是否同时替换报告合成模块的运行期端口。

        Yields:
            无返回值，仅在 with 块内生效。
        """
        runtime = fake_model_runtime(mock_llm)
        modules = ["orchestration", "subagents", "quick_answer"]
        if reporter:
            modules.append("reporter")
        with ExitStack() as stack:
            for module in modules:
                stack.enter_context(
                    patch(
                        f"taozhi.application.research.{module}.get_model_runtime",
                        return_value=runtime,
                    )
                )
            yield

    return patch_research_llm


@pytest.fixture(autouse=True)
def reset_tool_channels():
    """每个用例前后清空通道熔断与并发状态。"""
    from taozhi.infrastructure.tools.channels import reset_channels

    reset_channels()
    yield
    reset_channels()


def pytest_configure(config):
    """注册 slow 标记，声明需要调用 LLM 的端到端测试。

    Args:
        config: pytest 配置对象。
    """
    bootstrap_runtime(worker=True)
    config.addinivalue_line("markers", "slow: 需要调用 LLM 的端到端测试")
