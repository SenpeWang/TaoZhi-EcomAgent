"""pytest 配置：确保 src 在 sys.path 中，提供测试数据库夹具与运行期隔离。"""

import importlib.util
import os
import sys
from contextlib import ExitStack, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ.setdefault("ECOM_MODE", "test")
os.environ.setdefault("API_KEY", "")

from taozhi.interface.container import bootstrap_runtime


@lru_cache(maxsize=1)
def load_manage_database() -> Any:
    """加载 scripts/manage_database.py 模块并缓存模块实例。"""
    spec = importlib.util.spec_from_file_location(
        "manage_database", ROOT / "scripts/manage_database.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reset_and_seed_test_db(*, include_eval_tables: bool = True, seed: bool = True) -> Any:
    """清空共享测试库租户及业务表，并按需重新写入测试账号与基础语料。

    Args:
        include_eval_tables: 是否同时清空评测中心相关表。
        seed: 是否在清空后立即写入默认测试账号与语料。

    Returns:
        已加载的 manage_database 模块实例。
    """
    from taozhi.infrastructure.persistence.database import database_connection

    setup = load_manage_database()
    with database_connection() as conn:
        if include_eval_tables:
            conn.execute(
                "TRUNCATE eval_audit_logs, eval_baselines, eval_run_reports, eval_case_results, "
                "eval_runs, eval_dataset_snapshot_cases, eval_dataset_snapshots, "
                "eval_dataset_cases, eval_datasets, eval_profiles, jobs, tenants CASCADE"
            )
        else:
            conn.execute("TRUNCATE tenants CASCADE")
        conn.execute("TRUNCATE login_attempts")
    if seed:
        setup.seed_test()
    return setup


@pytest.fixture
def seed_test_database_fixture():
    """在用例前重置并填充共享测试数据库。"""
    return reset_and_seed_test_db()


@pytest.fixture(scope="session", autouse=True)
def isolate_memory_dir(tmp_path_factory):
    """隔离测试期长期记忆文件目录，避免污染默认工作区。"""
    if "ECOM_MEMORY_DIR" not in os.environ:
        os.environ["ECOM_MEMORY_DIR"] = str(tmp_path_factory.mktemp("memory"))


def fake_model_runtime(mock_llm: Any) -> Any:
    """构造研究链路模型运行期桩。

    Args:
        mock_llm: 替身模型客户端（含 chat/chat_json/stream/model）。

    Returns:
        与 ModelRuntime 契约同形状的运行期桩。
    """
    from contextlib import nullcontext
    from types import SimpleNamespace

    return SimpleNamespace(
        client=lambda **_: nullcontext(mock_llm), agent_client=lambda **_: nullcontext(mock_llm)
    )


@pytest.fixture
def research_llm():
    """替换研究链路的模型运行期端口为替身，供各研究测试复用。

    Returns:
        上下文管理器工厂：接收替身模型客户端，替换 Lead 上下文、子智能体、
        速答与报告合成的 get_model_runtime；reporter=False 时保留真实报告客户端的
        流式装配。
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
        modules = ["lead_agent", "lead_context", "subagents", "quick_answer"]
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
