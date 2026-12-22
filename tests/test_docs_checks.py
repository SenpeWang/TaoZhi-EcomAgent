"""文档链接、路径存活性与零豁免文档同步门禁测试。"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

spec = importlib.util.spec_from_file_location("check_docs", ROOT / "scripts/check_docs.py")
assert spec is not None and spec.loader is not None
check_docs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_docs)


def test_broken_relative_link_and_fenced_code_ignored(tmp_path: Path) -> None:
    """公开文档相对死链应报错，围栏代码块、外链及私有目录应忽略。"""
    (tmp_path / "docs/private").mkdir(parents=True)
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "docs/private/secret.md").write_text(
        "[broken](no_such_priv.md)\n", encoding="utf-8"
    )
    (tmp_path / "data/note.md").write_text("[broken](no_such_data.md)\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "```markdown\n[ignored](missing_in_fence.md)\n```\n"
        "[external](https://example.com)\n"
        "[broken](missing_target.md)\n",
        encoding="utf-8",
    )

    issues = check_docs.check_relative_links(tmp_path)

    assert len(issues) == 1
    assert "README.md: broken relative link -> missing_target.md" in issues[0]


def test_inline_code_paths_and_retired_layers(tmp_path: Path) -> None:
    """反引号路径校验应拦截不存在路径与已删除层引用，放行合法及通配路径。"""
    (tmp_path / "src/taozhi/domain").mkdir(parents=True)
    (tmp_path / "src/taozhi/domain/entity.py").write_text('"""实体。"""\n', encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "Valid: `src/taozhi/domain/entity.py` `tests/test_*.py` `src/<module>/file.py`.\n"
        "```text\n`src/taozhi/infrastructure/llm/ignored.py`\n```\n"
        "Missing: `src/taozhi/ghost.py`.\n"
        "Retired: `src/taozhi/infrastructure/llm/client.py` and `infrastructure/llm/router.py`.\n",
        encoding="utf-8",
    )

    issues = check_docs.check_inline_code_paths(tmp_path)

    assert len(issues) == 3
    assert any("src/taozhi/ghost.py" in item for item in issues)
    assert any("src/taozhi/infrastructure/llm/client.py" in item for item in issues)
    assert any("infrastructure/llm/router.py" in item for item in issues)


def test_strict_diff_and_working_tree_blocks_without_exemption(tmp_path: Path) -> None:
    """修改源码目录未同步对应 README/AGENTS 时应无豁免阻断，同步后放行。"""

    def run(*args: str) -> None:
        """在临时仓库执行 Git 命令。"""
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    run("init", "-b", "main")
    run("config", "user.name", "Test")
    run("config", "user.email", "test@example.invalid")
    (tmp_path / "src/taozhi/domain").mkdir(parents=True)
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "src/taozhi/domain/README.md").write_text("# domain\n", encoding="utf-8")
    (tmp_path / "src/taozhi/domain/sample.py").write_text('"""示例。"""\n', encoding="utf-8")
    (tmp_path / "config/README.md").write_text("# config\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# root\n", encoding="utf-8")
    run("add", "-A")
    run("commit", "-m", "init")

    (tmp_path / "src/taozhi/domain/sample.py").write_text('"""变更示例。"""\n', encoding="utf-8")
    assert check_docs.main(["--working-tree", "--strict"], repo_root=tmp_path) == 1

    (tmp_path / "src/taozhi/domain/README.md").write_text("# domain updated\n", encoding="utf-8")
    assert check_docs.main(["--working-tree", "--strict"], repo_root=tmp_path) == 0

    run("add", "-A")
    run("commit", "-m", "feat(domain): 同步文档")
    assert check_docs.main(["--diff", "HEAD~1", "HEAD", "--strict"], repo_root=tmp_path) == 0

    (tmp_path / "src/taozhi/domain/sample.py").write_text(
        '"""再次修改未改文档。"""\n', encoding="utf-8"
    )
    run("add", "-A")
    run("commit", "-m", "fix(domain): 仅改代码")
    assert check_docs.main(["--diff", "HEAD~1", "HEAD", "--strict"], repo_root=tmp_path) == 1
    assert check_docs.main(["--diff", "HEAD~1", "HEAD"], repo_root=tmp_path) == 0

    (tmp_path / "README.md").write_text("# root note\n", encoding="utf-8")
    (tmp_path / "config/test.env").write_text("ECOM_MODE=test\n", encoding="utf-8")
    run("add", "-A")
    run("commit", "-m", "docs: 仅改说明与配置")
    assert check_docs.main(["--diff", "HEAD~1", "HEAD", "--strict"], repo_root=tmp_path) == 0


def test_release_docs_naming_sections_and_index(tmp_path: Path) -> None:
    """发布文档检查应拦截非法命名、缺失必备章节与未登记索引，放行合规文档。"""
    rag_dir = tmp_path / "docs/release/rag"
    rag_dir.mkdir(parents=True)
    (rag_dir / "README.md").write_text(
        "[ok](2026-12-20-rag-algo-v1.md)\n",
        encoding="utf-8",
    )
    (rag_dir / "2026-12-20-rag-algo-v1.md").write_text(
        "# RAG v1\n"
        "## 1. 变更背景与目标\n"
        "## 2. 核心算法改动与源码模块\n"
        "## 3. 核心指标前后对比\n"
        "## 4. 可复现评测与入库命令\n",
        encoding="utf-8",
    )
    (rag_dir / "bad-name.md").write_text("# bad\n", encoding="utf-8")
    (rag_dir / "2026-12-21-rag-algo-v2.md").write_text(
        "# RAG v2\n## 1. 变更背景与目标\n",
        encoding="utf-8",
    )

    issues = check_docs.check_release_docs(tmp_path)

    assert any("bad-name.md: invalid release doc filename" in item for item in issues)
    assert any(
        "2026-12-21-rag-algo-v2.md: missing required section heading -> ## 2. 核心算法改动与源码模块"
        in item
        for item in issues
    )
    assert any(
        "2026-12-21-rag-algo-v2.md: not registered in docs/release/rag/README.md" in item
        for item in issues
    )
    assert not any("2026-12-20-rag-algo-v1.md" in item for item in issues)


def test_repo_docs_pass_all_checks() -> None:
    """当前真实仓库的全部公开文档校验应零异常通过。"""
    assert check_docs.run_all_checks(ROOT) == []
