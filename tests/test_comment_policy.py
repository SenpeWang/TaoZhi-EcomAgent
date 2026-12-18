"""注释策略守卫：仓库仅允许 docstring，并验证检查器能识别各类违规。"""

from __future__ import annotations

import subprocess

from scripts.check_comments import violations


def _init_repo(tmp_path) -> None:
    """把临时目录初始化为 Git 仓库并暂存全部文件。"""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)


def test_repository_has_no_non_docstring_comments():
    """仓库被跟踪文件不得出现任何非 docstring 注释。"""
    found = violations()
    assert not found, [item.render() for item in found]


def test_checker_flags_every_comment_kind(tmp_path):
    """检查器必须覆盖 Python、JS、Vue、CSS、配置与 SQL 注释。"""
    (tmp_path / "mod.py").write_text(
        '"""模块 docstring。"""\n\n\ndef run() -> None:\n    """函数 docstring。"""\n    value = 1  # 行内注释\n',
        encoding="utf-8",
    )
    (tmp_path / "app.ts").write_text(
        "/** JSDoc 允许。 */\nexport const value = 1; // 行尾注释\n/* 普通块注释 */\n",
        encoding="utf-8",
    )
    (tmp_path / "panel.vue").write_text(
        "<template>\n  <!-- 模板注释 -->\n  <div />\n</template>\n"
        '<script setup lang="ts">\n// 脚本注释\nconst value = 1;\n</script>\n',
        encoding="utf-8",
    )
    (tmp_path / "style.css").write_text("/* 样式注释 */\n:root { --x: 1; }\n", encoding="utf-8")
    (tmp_path / "service.yml").write_text("# 配置注释\nname: demo\n", encoding="utf-8")
    (tmp_path / "schema.sql").write_text(
        "-- 建表注释\nCREATE TABLE demo (id int);\n", encoding="utf-8"
    )
    _init_repo(tmp_path)
    found = violations(tmp_path)
    kinds = {violation.file for violation in found}
    assert {"mod.py", "app.ts", "panel.vue", "style.css", "service.yml", "schema.sql"} <= kinds


def test_checker_allows_docstrings_and_executable_shebang(tmp_path):
    """docstring、JSDoc 与可执行脚本 shebang 必须通过检查。"""
    script = tmp_path / "tool.py"
    script.write_text('#!/usr/bin/env python3\n"""脚本 docstring。"""\n', encoding="utf-8")
    script.chmod(0o755)
    (tmp_path / "lib.ts").write_text(
        "/** 导出的常量说明。 */\nexport const value = 1;\n", encoding="utf-8"
    )
    _init_repo(tmp_path)
    assert violations(tmp_path) == []


def test_checker_flags_missing_python_docstrings_and_frontend_jsdoc(tmp_path):
    """检查器必须捕获缺失的 Python 模块/类/函数 docstring 及前端导出 JSDoc。"""
    (tmp_path / "missing_mod.py").write_text(
        "class Item:\n"
        "    def __init__(self) -> None:\n"
        "        self.x = 1\n\n"
        "    def compute(self) -> int:\n"
        "        return self.x\n",
        encoding="utf-8",
    )
    web_src = tmp_path / "web/src"
    web_src.mkdir(parents=True)
    (web_src / "api.ts").write_text(
        "export function fetchItems() { return [] }\n", encoding="utf-8"
    )
    _init_repo(tmp_path)
    found = violations(tmp_path)
    details = [item.render() for item in found]
    assert any("missing_mod.py:1: Python 模块缺少 docstring" == d for d in details)
    assert any("missing_mod.py:1: Python 类缺少 docstring: Item" == d for d in details)
    assert any("missing_mod.py:5: Python 函数缺少 docstring: compute" == d for d in details)
    assert not any("__init__" in d for d in details)
    assert any("web/src/api.ts:1: 前端导出缺少 JSDoc: fetchItems" == d for d in details)
