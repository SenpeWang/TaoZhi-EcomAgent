"""架构 ratchet：分层债务只允许下降，禁止回退。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LIMITS = {
    "application_infra_imports": 0,
    "application_store_locators": 0,
    "interface_infra_imports": 0,
    "store_adapter_files": 0,
    "store_adapter_lines": 0,
    "evaluation_db_access": 0,
    "abstraction_lines": 653,
}


def _metrics() -> dict[str, int]:
    """运行架构度量脚本并返回指标。"""
    output = subprocess.check_output(
        [sys.executable, "scripts/architecture_metrics.py"],
        cwd=ROOT,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": "."},
    )
    values = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            values[parts[0]] = int(parts[1])
    return values


def test_architecture_debt_does_not_increase() -> None:
    """分层债务指标不得超过基线；后续工作包只允许下降。"""
    actual = _metrics()
    violations = {
        name: actual.get(name) for name, limit in LIMITS.items() if actual.get(name, 10**9) > limit
    }
    assert not violations, violations
