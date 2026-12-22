"""环境文件契约：模板覆盖、唯一加载链与测试环境免密。"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

from taozhi.config import PROJECT_ROOT, Settings, load_env, resolve_env_file

ROOT = PROJECT_ROOT
EXAMPLE = ROOT / ".env.example"
TEST_ENV = ROOT / "config" / "test.env"
SECRET_SUFFIXES = (
    "_API_KEY",
    "_SECRET_KEY",
    "_TOKEN",
    "_PASSWORD",
    "_KEY",
    "PGPASSWORD",
    "JWT_SECRET",
)


def _example_keys() -> set[str]:
    """返回示例模板声明的全部键。"""
    return {key for key, value in dotenv_values(EXAMPLE).items() if value is not None}


def _settings_env_keys() -> set[str]:
    """返回 Settings 接受的全部环境变量名。"""
    return {str(field.alias or name).upper() for name, field in Settings.model_fields.items()}


def _tracked_texts() -> str:
    """返回全部被跟踪文本文件的内容（排除模板本身）。"""
    names = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    parts = []
    for name in names:
        if name == ".env.example":
            continue
        path = ROOT / name
        if path.suffix not in {
            ".py",
            ".yml",
            ".yaml",
            ".ini",
            ".conf",
            ".sh",
            ".toml",
        } and path.name not in {
            "Dockerfile",
            "Makefile",
            "docker-compose.yml",
        }:
            continue
        try:
            parts.append(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, OSError):
            continue
    return "\n".join(parts)


def test_example_covers_every_settings_field():
    """.env.example 必须覆盖 Settings 的全部字段与别名。"""
    missing = _settings_env_keys() - _example_keys()
    assert not missing, sorted(missing)


def test_example_has_no_dead_keys():
    """.env.example 不得声明仓库代码与配置都未使用的死键。"""
    blob = _tracked_texts()
    dead = {key for key in _example_keys() if key not in _settings_env_keys() and key not in blob}
    assert not dead, sorted(dead)


def test_example_contains_no_secrets():
    """.env.example 的密钥类字段必须为空。"""
    values = dotenv_values(EXAMPLE)
    leaked = [
        key for key, value in values.items() if key and value and key.endswith(SECRET_SUFFIXES)
    ]
    assert not leaked, leaked


def test_shared_test_environment_is_passwordless():
    """共享测试环境只允许模式、租户与免密连接串。"""
    values = dotenv_values(TEST_ENV)
    assert values["ECOM_MODE"] == "test"
    parts = urlsplit(values["ECOM_TEST_DATABASE_URL"])
    assert parts.path == "/ecom_test"
    assert parts.password is None
    assert set(values) == {"ECOM_MODE", "ECOM_TENANT_CODE", "ECOM_TEST_DATABASE_URL"}


def test_env_file_is_never_tracked():
    """私有 .env 不得进入版本库。"""
    result = subprocess.run(
        ["git", "ls-files", "--error-unmatch", ".env"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0


def test_environment_precedence_process_over_file(monkeypatch, tmp_path):
    """进程环境优先于 ECOM_ENV_FILE 指定的文件。"""
    override = tmp_path / "override.env"
    override.write_text(
        "ECOM_MODE=test\nECOM_TEST_DATABASE_URL=postgresql://file@127.0.0.1:15432/ecom_test\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ECOM_ENV_FILE", str(override))
    monkeypatch.setenv("ECOM_TEST_DATABASE_URL", "postgresql://process@127.0.0.1:15432/ecom_test")
    assert resolve_env_file("test") == override
    merged = load_env("test")
    assert merged["ECOM_TEST_DATABASE_URL"] == ("postgresql://process@127.0.0.1:15432/ecom_test")


def test_mode_selects_shared_test_environment(monkeypatch):
    """测试模式解析到提交入库的共享测试环境。"""
    monkeypatch.delenv("ECOM_ENV_FILE", raising=False)
    assert resolve_env_file("test") == TEST_ENV
    assert resolve_env_file("production") == ROOT / ".env"


ALLOWED_DIRECT_ENV_FILES = {
    "config.py",
    "infrastructure/knowledge/storage.py",
    "application/evaluation/execution.py",
}


def _find_scattered_env_reads(pkg_root: Path) -> list[str]:
    """扫描包源码中除白名单外对 os.getenv 与 os.environ 的直接读取。"""
    violations: list[str] = []
    for path in sorted(pkg_root.rglob("*.py")):
        rel = path.relative_to(pkg_root).as_posix()
        if rel in ALLOWED_DIRECT_ENV_FILES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "os"
                and node.func.attr == "getenv"
            ):
                violations.append(
                    f"{rel}:{node.lineno} 禁止直接调用 os.getenv，请统一在 src/taozhi/config.py 的 Settings 中声明"
                )
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and node.attr == "environ"
            ):
                violations.append(
                    f"{rel}:{node.lineno} 禁止直接访问 os.environ，请统一在 src/taozhi/config.py 的 Settings 中声明"
                )
    return violations


def test_no_scattered_env_reads_outside_config():
    """业务代码不得散落 os.getenv/os.environ 默认值，配置统一收口于 Settings。"""
    assert _find_scattered_env_reads(ROOT / "src" / "taozhi") == []


def test_scattered_env_guard_catches_violation(tmp_path: Path):
    """环境变量收口守卫应能拦截业务模块中新增的 os.getenv 与 os.environ 读取。"""
    sample = tmp_path / "application" / "demo.py"
    sample.parent.mkdir(parents=True)
    sample.write_text(
        '"""示例模块。"""\nimport os\nA = os.getenv("FOO", "bar")\nB = os.environ.get("BAZ")\n',
        encoding="utf-8",
    )
    hits = _find_scattered_env_reads(tmp_path)
    assert len(hits) == 2
    assert any("os.getenv" in item for item in hits)
    assert any("os.environ" in item for item in hits)
