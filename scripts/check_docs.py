"""仓库公开文档链接、反引号路径存活性与零豁免变更同步门禁。"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
}
IGNORED_DOC_PREFIXES = ("docs/private/", "data/")
MANAGED_CODE_PATH_PREFIXES = (
    "src/",
    "scripts/",
    "migrations/",
    "evals/",
    "tests/",
    "web/src/",
    "docs/",
    "config/",
)
RETIRED_LAYER_PREFIXES = (
    "src/taozhi/infrastructure/llm/",
    "infrastructure/llm/",
)
INLINE_PATH_SUFFIXES = (".py", ".ts", ".vue", ".css", ".md", ".sql")
CODE_SYNC_ROOT_PREFIXES = ("src/", "scripts/", "migrations/", "evals/", "tests/", "web/src/")

FENCE_PATTERN = re.compile(r"```[\s\S]*?```")
MARKDOWN_LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
INLINE_CODE_PATTERN = re.compile(r"`([^`\r\n]+)`")
RELEASE_DOC_DIRS = {
    "docs/release/rag": re.compile(r"^\d{4}-\d{2}-\d{2}-rag-algo-v\d+(?:-r\d+)?\.md$"),
    "docs/release/agents": re.compile(r"^\d{4}-\d{2}-\d{2}-agent-algo-v\d+(?:-r\d+)?\.md$"),
}
RELEASE_REQUIRED_HEADING_PREFIXES = (
    "## 1. 变更背景与目标",
    "## 2. 核心算法改动与源码模块",
    "## 3. 核心指标前后对比",
    "## 4. 可复现评测",
)


def _collect_public_markdown_files(repo_root: Path) -> list[Path]:
    """收集仓库内公开 Markdown 文档路径（忽略 docs/private/ 与 data/）。

    Args:
        repo_root: 仓库根目录。

    Returns:
        按相对路径排序的 Markdown 文件绝对路径列表。
    """
    candidates: list[Path] = []
    if (repo_root / ".git").exists():
        proc = subprocess.run(
            ["git", "-c", "core.quotePath=false", "ls-files", "*.md"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            for rel_path in proc.stdout.splitlines():
                clean_rel = rel_path.strip().replace("\\", "/")
                if not clean_rel or clean_rel.startswith(IGNORED_DOC_PREFIXES):
                    continue
                full_path = repo_root / clean_rel
                if full_path.is_file():
                    candidates.append(full_path)
            return sorted(set(candidates))

    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
        rel_dir = Path(dirpath).relative_to(repo_root).as_posix()
        if rel_dir != "." and f"{rel_dir}/".startswith(IGNORED_DOC_PREFIXES):
            dirnames[:] = []
            continue
        for filename in sorted(filenames):
            if not filename.endswith(".md"):
                continue
            full_path = Path(dirpath) / filename
            rel_file = full_path.relative_to(repo_root).as_posix()
            if not rel_file.startswith(IGNORED_DOC_PREFIXES):
                candidates.append(full_path)
    return sorted(set(candidates))


def check_relative_links(repo_root: Path) -> list[str]:
    """检查所有公开 Markdown 文档中的相对链接是否可达。

    Args:
        repo_root: 仓库根目录。

    Returns:
        失效相对链接的告警列表。
    """
    issues: list[str] = []
    for doc_path in _collect_public_markdown_files(repo_root):
        doc_rel = doc_path.relative_to(repo_root).as_posix()
        stripped_text = FENCE_PATTERN.sub("", doc_path.read_text(encoding="utf-8"))
        for match in MARKDOWN_LINK_PATTERN.finditer(stripped_text):
            raw_target = match.group(1).split("#", 1)[0].strip()
            if not raw_target or raw_target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (doc_path.parent / raw_target).resolve()
            if not resolved.exists():
                issues.append(f"{doc_rel}: broken relative link -> {raw_target}")
    return issues


def check_inline_code_paths(repo_root: Path) -> list[str]:
    """检查正文反引号内代码/文档路径是否真实存在，且未引用已删除层。

    Args:
        repo_root: 仓库根目录。

    Returns:
        失效路径或已删除层引用的告警列表。
    """
    issues: list[str] = []
    skip_markers = ("*", "{", "}", "<", ">", "...", " ")
    for doc_path in _collect_public_markdown_files(repo_root):
        doc_rel = doc_path.relative_to(repo_root).as_posix()
        stripped_text = FENCE_PATTERN.sub("", doc_path.read_text(encoding="utf-8"))
        for match in INLINE_CODE_PATTERN.finditer(stripped_text):
            raw_token = match.group(1).strip()
            candidate = raw_token.split("#", 1)[0].strip()
            if not candidate or any(marker in candidate for marker in skip_markers):
                continue
            if candidate.startswith(IGNORED_DOC_PREFIXES):
                continue
            if candidate.startswith(RETIRED_LAYER_PREFIXES):
                issues.append(f"{doc_rel}: retired layer reference -> {raw_token}")
                continue
            if candidate.startswith(MANAGED_CODE_PATH_PREFIXES) and candidate.endswith(
                INLINE_PATH_SUFFIXES
            ):
                if not (repo_root / candidate).exists():
                    issues.append(f"{doc_rel}: nonexistent code/doc path reference -> {raw_token}")
    return issues


def check_release_docs(repo_root: Path) -> list[str]:
    """检查算法演进发布文档的命名规范、必备章节与子目录索引登记。

    Args:
        repo_root: 仓库根目录。

    Returns:
        违反发布文档契约的告警列表。
    """
    issues: list[str] = []
    for rel_dir, name_pattern in RELEASE_DOC_DIRS.items():
        folder = repo_root / rel_dir
        if not folder.is_dir():
            continue
        readme_path = folder / "README.md"
        readme_text = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
        for doc_path in sorted(folder.glob("*.md")):
            if doc_path.name in {"README.md", "AGENTS.md"}:
                continue
            doc_rel = doc_path.relative_to(repo_root).as_posix()
            if not name_pattern.fullmatch(doc_path.name):
                issues.append(
                    f"{doc_rel}: invalid release doc filename (expected YYYY-MM-DD-<rag|agent>-algo-v<N>.md)"
                )
                continue
            headings = [
                line.strip()
                for line in doc_path.read_text(encoding="utf-8").splitlines()
                if line.startswith("## ")
            ]
            for prefix in RELEASE_REQUIRED_HEADING_PREFIXES:
                if not any(heading.startswith(prefix) for heading in headings):
                    issues.append(f"{doc_rel}: missing required section heading -> {prefix}")
            if doc_path.name not in readme_text:
                issues.append(f"{doc_rel}: not registered in {rel_dir}/README.md")
    return issues


def run_all_checks(repo_root: Path) -> list[str]:
    """执行全部静态公开文档一致性检查。

    Args:
        repo_root: 仓库根目录。

    Returns:
        全部违规消息列表。
    """
    issues: list[str] = []
    issues.extend(check_relative_links(repo_root))
    issues.extend(check_inline_code_paths(repo_root))
    issues.extend(check_release_docs(repo_root))
    return issues


def _nearest_doc_dir(file_rel: str, repo_root: Path) -> str:
    """从文件父目录向上查找最近含 README.md 或 AGENTS.md 的受管目录。

    Args:
        file_rel: 相对仓库根目录的文件路径。
        repo_root: 仓库根目录。

    Returns:
        受管目录相对路径（POSIX）；若命中仓库根则返回 "."。
    """
    resolved_root = repo_root.resolve()
    current_dir = (resolved_root / file_rel).parent
    fallback_dir = current_dir
    while current_dir != resolved_root and current_dir != current_dir.parent:
        if (current_dir / "README.md").is_file() or (current_dir / "AGENTS.md").is_file():
            return current_dir.relative_to(resolved_root).as_posix()
        current_dir = current_dir.parent
    if fallback_dir == resolved_root:
        return "."
    return fallback_dir.relative_to(resolved_root).as_posix()


def collect_doc_sync_errors(changed_files: Sequence[str], repo_root: Path) -> list[str]:
    """根据变更文件列表校验对应源码目录是否同步更新 README.md 或 AGENTS.md。

    Args:
        changed_files: 本次变更的仓库相对路径集合。
        repo_root: 仓库根目录。

    Returns:
        未同步文档目录对应的错误消息列表。
    """
    normalized = {path.replace("\\", "/").removeprefix("./") for path in changed_files if path}
    touched_dirs: set[str] = set()
    for rel_path in normalized:
        if rel_path.endswith(".md") or not rel_path.startswith(CODE_SYNC_ROOT_PREFIXES):
            continue
        doc_dir = _nearest_doc_dir(rel_path, repo_root)
        if doc_dir != ".":
            touched_dirs.add(doc_dir)

    errors: list[str] = []
    for doc_dir in sorted(touched_dirs):
        readme_rel = f"{doc_dir}/README.md"
        agents_rel = f"{doc_dir}/AGENTS.md"
        if readme_rel not in normalized and agents_rel not in normalized:
            errors.append(
                f"Changed files under {doc_dir}/ without updating {readme_rel} or {agents_rel}."
            )
    return errors


def _git_diff_files(repo_root: Path, base_ref: str, head_ref: str) -> list[str]:
    """获取两个 Git 提交区间内的变更文件列表。

    Args:
        repo_root: 仓库根目录。
        base_ref: 基准提交引用。
        head_ref: 目标提交引用。

    Returns:
        变更文件的相对路径列表。
    """
    if base_ref == head_ref:
        return []
    proc = subprocess.run(
        ["git", "-c", "core.quotePath=false", "diff", "--name-only", f"{base_ref}...{head_ref}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        fallback = subprocess.run(
            ["git", "-c", "core.quotePath=false", "diff", "--name-only", base_ref, head_ref],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if fallback.returncode != 0:
            return []
        return [line.strip() for line in fallback.stdout.splitlines() if line.strip()]
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _parse_porcelain_paths(porcelain_output: str) -> list[str]:
    """解析 git status --porcelain 输出中的相对路径列表。

    Args:
        porcelain_output: git status --porcelain 标准输出文本。

    Returns:
        仓库相对路径列表。
    """
    paths: list[str] = []
    for raw_line in porcelain_output.splitlines():
        if len(raw_line) < 4:
            continue
        entry = raw_line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        if entry.startswith('"') and entry.endswith('"') and len(entry) >= 2:
            entry = entry[1:-1]
        if entry:
            paths.append(entry)
    return paths


def _git_working_tree_files(repo_root: Path) -> list[str]:
    """获取当前工作区已修改与未跟踪的文件路径列表。

    Args:
        repo_root: 仓库根目录。

    Returns:
        当前工作区涉及的相对路径列表。
    """
    proc = subprocess.run(
        ["git", "-c", "core.quotePath=false", "status", "--porcelain"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return _parse_porcelain_paths(proc.stdout)


def main(argv: Sequence[str] | None = None, repo_root: Path | None = None) -> int:
    """CLI 入口：执行公开文档静态校验与零豁免同步检查。

    Args:
        argv: 可选命令行参数序列。
        repo_root: 可选仓库根目录，默认自动解析脚本上级目录。

    Returns:
        通过返回 0，检出问题或在 --strict 下存在未同步目录返回 1。
    """
    parser = argparse.ArgumentParser(description="Check documentation consistency and sync")
    parser.add_argument(
        "--diff",
        nargs=2,
        metavar=("BASE", "HEAD"),
        help="Check changed directories between git refs BASE and HEAD",
    )
    parser.add_argument(
        "--working-tree",
        action="store_true",
        help="Check changed directories in current uncommitted working tree",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail unconditionally with exit code 1 when changed directories lack doc updates",
    )
    args = parser.parse_args(argv)
    resolved_root = (repo_root or ROOT).resolve()

    if args.diff:
        changed = _git_diff_files(resolved_root, args.diff[0], args.diff[1])
        sync_errors = collect_doc_sync_errors(changed, resolved_root)
        if not sync_errors:
            print("PR/diff doc-sync check: all changed directories synced.")
            return 0
        if args.strict:
            for item in sync_errors:
                print(f"::error::{item}")
            print(
                "::error::Doc sync gate blocked: update the corresponding README.md or AGENTS.md."
            )
            return 1
        for item in sync_errors:
            print(f"::warning::{item}")
        return 0

    if args.working_tree:
        changed = _git_working_tree_files(resolved_root)
        sync_errors = collect_doc_sync_errors(changed, resolved_root)
        if not sync_errors:
            print("Working-tree doc-sync check: all changed directories synced.")
            return 0
        if args.strict:
            for item in sync_errors:
                print(f"DOC SYNC ERROR: {item}")
            return 1
        for item in sync_errors:
            print(f"DOC SYNC REMINDER: {item}")
        return 0

    issues = run_all_checks(resolved_root)
    if issues:
        for issue in issues:
            print(f"DOC CHECK FAILED: {issue}")
        print(f"Failed: found {len(issues)} documentation issue(s).")
        return 1

    checked_count = len(_collect_public_markdown_files(resolved_root))
    print(f"Checked {checked_count} public markdown file(s): 0 issues.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
