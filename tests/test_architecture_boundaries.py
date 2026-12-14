"""架构边界 ratchet：迁移期间禁止新增 application→infrastructure 依赖。"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src/taozhi/application"
DOMAIN = ROOT / "src/taozhi/domain"


def _infra_imports(path: Path) -> list[str]:
    """返回文件直接 import infrastructure 的模块名。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("taozhi.infrastructure")
        ):
            found.append(node.module)
        elif isinstance(node, ast.Import):
            found.extend(
                alias.name for alias in node.names if alias.name.startswith("taozhi.infrastructure")
            )
    return found


def test_domain_has_no_application_or_infrastructure_dependency() -> None:
    """domain 只能依赖标准库与 domain。"""
    violations = []
    for path in DOMAIN.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith(
                    ("taozhi.application", "taozhi.infrastructure", "taozhi.interface")
                )
            ):
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
            elif isinstance(node, ast.Import):
                violations.extend(
                    f"{path.relative_to(ROOT)}:{node.lineno}"
                    for alias in node.names
                    if alias.name.startswith(("taozhi.application", "taozhi.infrastructure"))
                )
    assert not violations, violations


def test_application_has_no_infrastructure_dependency() -> None:
    """application→infrastructure 依赖必须为 0。"""
    current = {path.relative_to(ROOT): _infra_imports(path) for path in APP.rglob("*.py")}
    total = sum(len(modules) for modules in current.values())
    assert total == 0, {name: modules for name, modules in current.items() if modules}


def test_rag_application_has_no_infrastructure_dependency() -> None:
    """RAG application 已完成端口化，不得再新增 infrastructure 直连。"""
    current = {path.relative_to(ROOT): _infra_imports(path) for path in (APP / "rag").rglob("*.py")}
    assert not any(current.values()), {
        name: modules for name, modules in current.items() if modules
    }
