"""架构度量：分层依赖、服务定位器、接口/适配器规模。"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/taozhi"
STORE_BINDING_ADAPTER_NAMES = {"store_bindings.py", "worker_runtime.py"}


def _lines(paths) -> int:
    """统计文件物理行数。"""
    total = 0
    for path in paths:
        try:
            total += len(path.read_text(encoding="utf-8").splitlines())
        except OSError:
            continue
    return total


def _statements(paths) -> int:
    """统计 Python 抽象语法树逻辑语句数，使度量与 PEP 8 换行风格解耦。"""
    total = 0
    for path in paths:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        total += sum(1 for node in ast.walk(tree) if isinstance(node, ast.stmt))
    return total


def _imports(path: Path) -> list[str]:
    """返回文件导入的 taozhi 模块名。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
        elif isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
    return found


def main() -> int:
    """输出当前架构基线指标。"""
    app = SRC / "application"
    interface = SRC / "interface"
    app_infra = []
    store_calls = 0
    for path in app.rglob("*.py"):
        for module in _imports(path):
            if module.startswith(
                ("taozhi.infrastructure", "taozhi.infrastructure.llm", "taozhi.core")
            ):
                app_infra.append(f"{path.relative_to(ROOT)} -> {module}")
        store_calls += path.read_text(encoding="utf-8").count("get_services_store(")
        store_calls += path.read_text(encoding="utf-8").count("get_document_store(")
        store_calls += path.read_text(encoding="utf-8").count("get_bi_store(")
        store_calls += path.read_text(encoding="utf-8").count("get_guard_store(")
        store_calls += path.read_text(encoding="utf-8").count("get_evaluation_store(")
        store_calls += path.read_text(encoding="utf-8").count("get_research_store(")
    interface_infra = []
    for path in interface.rglob("*.py"):
        if path.name == "container.py":
            continue
        for module in _imports(path):
            if module.startswith(
                ("taozhi.infrastructure", "taozhi.core", "taozhi.infrastructure.llm")
            ):
                interface_infra.append(f"{path.relative_to(ROOT)} -> {module}")
    contracts = list((SRC / "domain" / "interfaces").glob("*.py"))
    application_contracts = [
        SRC / "application/agent/interfaces.py",
        SRC / "application/common/guard.py",
        SRC / "application/common/guard_context.py",
        SRC / "application/common/worker_runtime.py",
    ]
    adapters = [
        path
        for path in (SRC / "infrastructure").rglob("*.py")
        if path.name in STORE_BINDING_ADAPTER_NAMES
    ]
    all_py = [
        p
        for p in list((ROOT / "src").rglob("*.py"))
        + list((ROOT / "evals").rglob("*.py"))
        + list((ROOT / "tests").rglob("*.py"))
        + list((ROOT / "scripts").rglob("*.py"))
        if "__pycache__" not in str(p)
    ]
    print("application_infra_imports", len(app_infra))
    for item in app_infra[:20]:
        print("  ", item)
    print("application_store_locators", store_calls)
    print("interface_infra_imports", len(interface_infra))
    for item in interface_infra[:20]:
        print("  ", item)
    contract_lines = _statements(contracts) + _statements(
        [p for p in application_contracts if p.is_file()]
    )
    adapter_lines = _statements(adapters)
    print("domain_interface_lines", _statements(contracts))
    print(
        "application_contract_lines", _statements([p for p in application_contracts if p.is_file()])
    )
    print("store_adapter_files", len(adapters))
    print("store_adapter_lines", adapter_lines)
    evaluation_db = 0
    for path in (ROOT / "evals").rglob("*.py"):
        if "__pycache__" in str(path) or "evals/tests" in str(path):
            continue
        source = path.read_text(encoding="utf-8")
        evaluation_db += sum(
            source.count(name)
            for name in ("database_connection(", "fetch_all(", "fetch_one(", "conn.execute(")
        )
        evaluation_db += sum(
            1 for module in _imports(path) if module.startswith("taozhi.infrastructure.persistence")
        )
    print("abstraction_lines", contract_lines + adapter_lines)
    print("evaluation_db_access", evaluation_db)
    print("total_python_lines", _lines(all_py))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
