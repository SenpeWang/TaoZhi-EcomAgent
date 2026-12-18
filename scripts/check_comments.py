"""仓库注释与文档字符串策略检查：只允许 docstring/JSDoc，并强制 Python 与前端导出完整书写。

规则：
- Python 仅允许模块/类/函数 docstring（STRING token），拒绝全部 COMMENT token；
  唯一例外是可执行脚本首行的 shebang。
- 除 ``data/`` 外的所有 Python 模块、类与函数（双下划线魔法方法除外）必须写 docstring。
- TS/JS/Vue 脚本仅允许 JSDoc（``/** ... */``），拒绝 ``//`` 与普通 ``/* ... */``；
  ``web/`` 顶层与 ``web/src/`` 下导出的声明前必须有 JSDoc。
- Vue/HTML 拒绝 ``<!-- ... -->``。
- CSS/SCSS 无 docstring 概念，拒绝全部注释。
- YAML/TOML/INI/CFG/CONF/ENV/Dockerfile/Makefile/gitignore 系列拒绝整行 ``#``；
  INI 系列同时拒绝整行 ``;``；SQL 拒绝整行 ``--``。
- Markdown、JSON、CSV、SVG 等资料文件不做注释检查。
"""

from __future__ import annotations

import ast
import io
import re
import subprocess
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SKIP_SUFFIXES = {
    ".md",
    ".json",
    ".jsonl",
    ".csv",
    ".svg",
    ".pdf",
    ".docx",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".lock",
    ".pyc",
    ".map",
    ".txt",
    ".xlsx",
    ".xls",
    ".zip",
    ".gz",
}
JS_SUFFIXES = {".ts", ".tsx", ".js", ".cjs", ".mjs"}
HTML_SUFFIXES = {".html", ".vue"}
CSS_SUFFIXES = {".css", ".scss"}
HASH_SUFFIXES = {".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf"}
HASH_NAMES = {
    ".gitignore",
    ".dockerignore",
    ".gitattributes",
    ".editorconfig",
    "Dockerfile",
    "Makefile",
}
SHELL_SUFFIXES = {".sh", ".bash"}
SQL_SUFFIXES = {".sql"}
JS_SCRIPT = re.compile(r"(?is)<script[^>]*>(.*?)</script>")
HTML_COMMENT = re.compile(r"(?s)<!--.*?-->")
FRONTEND_JSDOC_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"}
FRONTEND_EXPORT = re.compile(
    r"^\s*export\s+(?:async\s+)?(?:default\s+)?(?:function|const|class|interface|type)\s+"
    r"([A-Za-z0-9_$]+)"
)


@dataclass(frozen=True)
class Violation:
    """一处违反注释策略的位置。"""

    file: str
    line: int
    detail: str

    def render(self) -> str:
        """渲染为可读的单行报告。"""
        return f"{self.file}:{self.line}: {self.detail}"


def _read_text(path: Path) -> str | None:
    """读取 UTF-8 文本；二进制或不可读文件返回 None。"""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:2048]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _line_of(text: str, offset: int) -> int:
    """返回字符偏移所在的行号（从 1 开始）。"""
    return text.count("\n", 0, offset) + 1


def _js_violations(text: str, base_line: int = 1) -> Iterator[tuple[int, str]]:
    """扫描 JS/TS 片段中的 ``//`` 与非 JSDoc 块注释。"""
    index, line, size = 0, base_line, len(text)
    while index < size:
        char = text[index]
        if char == "\n":
            line += 1
            index += 1
            continue
        if char in "\"'`":
            quote = char
            index += 1
            while index < size:
                current = text[index]
                if current == "\\":
                    index += 2
                    continue
                if current == quote:
                    index += 1
                    break
                if current == "\n":
                    line += 1
                index += 1
            continue
        if char == "/" and index + 1 < size:
            following = text[index + 1]
            if following == "/":
                end = text.find("\n", index)
                end = size if end == -1 else end
                yield line, text[index:end][:80]
                index = end
                continue
            if following == "*":
                end = text.find("*/", index + 2)
                end = size if end == -1 else end + 2
                block = text[index:end]
                if not block.startswith("/**"):
                    yield line, block[:80].replace("\n", " ")
                line += block.count("\n")
                index = end
                continue
        index += 1


def _check_python(path: Path, name: str, text: str | None = None) -> Iterator[Violation]:
    """检查 Python 文件是否只含 docstring（含首行可执行 shebang 例外）。"""
    executable = bool(path.stat().st_mode & 0o111)
    source = _read_text(path) if text is None else text
    for token in tokenize.generate_tokens(io.StringIO(source or "").readline):
        if token.type != tokenize.COMMENT:
            continue
        if token.start == (1, 0) and token.string.startswith("#!") and executable:
            continue
        yield Violation(name, token.start[0], f"Python 注释 {token.string[:80]}")


def python_missing_docstrings(
    name: str,
    text: str,
    *,
    include_module: bool = True,
    include_members: bool = True,
) -> list[Violation]:
    """检查 Python 文件是否缺失模块、类或函数 docstring。"""
    if not name or name.startswith("data/"):
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [Violation(name, 1, "Python 语法错误，无法校验 docstring")]
    found: list[Violation] = []
    if include_module and not ast.get_docstring(tree):
        found.append(Violation(name, 1, "Python 模块缺少 docstring"))
    if include_members:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("__") and node.name.endswith("__"):
                    continue
                if not ast.get_docstring(node):
                    found.append(
                        Violation(name, node.lineno, f"Python 函数缺少 docstring: {node.name}")
                    )
            elif isinstance(node, ast.ClassDef):
                if not ast.get_docstring(node):
                    found.append(
                        Violation(name, node.lineno, f"Python 类缺少 docstring: {node.name}")
                    )
    return found


def _jsdoc_precedes(lines: list[str], index: int) -> bool:
    """判断导出声明上方最近非空行是否以 JSDoc 结束标记结尾。"""
    cursor = index - 1
    while cursor >= 0 and not lines[cursor].strip():
        cursor -= 1
    return cursor >= 0 and lines[cursor].strip().endswith("*/")


def frontend_missing_jsdoc(name: str, text: str) -> list[Violation]:
    """检查前端 ``web/src/`` 与 ``web/`` 顶层脚本导出是否带有 JSDoc。"""
    suffix = Path(name).suffix.lower()
    if suffix not in FRONTEND_JSDOC_SUFFIXES:
        return []
    in_scope = name.startswith("web/src/") or (name.startswith("web/") and name.count("/") == 1)
    if not in_scope:
        return []
    found: list[Violation] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = FRONTEND_EXPORT.match(line)
        if match and not _jsdoc_precedes(lines, index):
            found.append(Violation(name, index + 1, f"前端导出缺少 JSDoc: {match.group(1)}"))
    return found


def _check_js(name: str, text: str) -> Iterator[Violation]:
    """检查 TS/JS 文件是否只剩 JSDoc。"""
    for line, snippet in _js_violations(text):
        yield Violation(name, line, f"JS 注释 {snippet}")


def _check_vue(name: str, text: str) -> Iterator[Violation]:
    """检查 Vue 单文件组件：模板注释与脚本注释都要清理。"""
    for match in HTML_COMMENT.finditer(text):
        yield Violation(name, _line_of(text, match.start()), "HTML 注释 <!-- -->")
    for match in JS_SCRIPT.finditer(text):
        base_line = _line_of(text, match.start(1))
        for line, snippet in _js_violations(match.group(1), base_line):
            yield Violation(name, line, f"Vue 脚本注释 {snippet}")


def _check_html(name: str, text: str) -> Iterator[Violation]:
    """检查 HTML 模板注释。"""
    for match in HTML_COMMENT.finditer(text):
        yield Violation(name, _line_of(text, match.start()), "HTML 注释 <!-- -->")


def _check_css(name: str, text: str) -> Iterator[Violation]:
    """检查 CSS/SCSS 注释（样式表没有 docstring 概念）。"""
    for match in re.finditer(r"(?s)/\*.*?\*/", text):
        snippet = match.group(0)[:80].replace("\n", " ")
        yield Violation(name, _line_of(text, match.start()), f"CSS 注释 {snippet}")
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("//"):
            yield Violation(name, line_no, f"SCSS 注释 {line.strip()[:80]}")


def _check_hash_lines(
    name: str, text: str, *, executable: bool, semicolon: bool = False
) -> Iterator[Violation]:
    """检查 ``#``/``;`` 整行注释；可执行脚本首行 shebang 例外。"""
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("\\#"):
            continue
        if stripped.startswith("#"):
            if line_no == 1 and stripped.startswith("#!") and executable:
                continue
            yield Violation(name, line_no, f"配置注释 {stripped[:80]}")
        elif semicolon and stripped.startswith(";"):
            yield Violation(name, line_no, f"配置注释 {stripped[:80]}")


def _check_sql(name: str, text: str) -> Iterator[Violation]:
    """检查 SQL 整行 ``--`` 注释。"""
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("--"):
            yield Violation(name, line_no, f"SQL 注释 {line.strip()[:80]}")


def _file_kind(name: str, suffix: str) -> str:
    """按扩展名与文件名判定检查类型。"""
    if suffix == ".py":
        return "python"
    if suffix in JS_SUFFIXES:
        return "js"
    if suffix in CSS_SUFFIXES:
        return "css"
    if suffix in HTML_SUFFIXES:
        return "html"
    if suffix in SQL_SUFFIXES:
        return "sql"
    if suffix in SHELL_SUFFIXES:
        return "shell"
    if suffix in HASH_SUFFIXES:
        return "hash"
    if name in HASH_NAMES or name.startswith(".env") or name.endswith(".env"):
        return "hash"
    return "skip"


def tracked_files(root: Path = ROOT) -> list[Path]:
    """返回仓库中全部已跟踪文件。"""
    output = subprocess.check_output(["git", "ls-files"], cwd=root, text=True)
    return [root / line for line in output.splitlines() if line]


def violations(root: Path = ROOT) -> list[Violation]:
    """扫描仓库并返回全部违反注释策略的位置。"""
    found: list[Violation] = []
    for path in tracked_files(root):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        kind = _file_kind(path.name, suffix)
        if kind == "skip" or suffix in SKIP_SUFFIXES:
            continue
        text = _read_text(path)
        if text is None:
            continue
        executable = bool(path.stat().st_mode & 0o111)
        if kind == "python":
            found.extend(_check_python(path, name, text))
            found.extend(python_missing_docstrings(name, text))
        elif kind == "js":
            found.extend(_check_js(name, text))
            found.extend(frontend_missing_jsdoc(name, text))
        elif kind == "css":
            found.extend(_check_css(name, text))
        elif kind == "html":
            found.extend(_check_vue(name, text) if suffix == ".vue" else _check_html(name, text))
            if suffix == ".vue":
                found.extend(frontend_missing_jsdoc(name, text))
        elif kind == "sql":
            found.extend(_check_sql(name, text))
        elif kind == "shell":
            found.extend(_check_hash_lines(name, text, executable=executable))
        elif kind == "hash":
            found.extend(_check_hash_lines(name, text, executable=executable, semicolon=True))
    return sorted(found, key=lambda item: (item.file, item.line, item.detail))


def main() -> int:
    """命令行入口：输出违规列表并返回非零状态码。"""
    found = violations()
    if not found:
        print("注释与文档字符串策略检查通过：仅保留 docstring/JSDoc 且无缺漏")
        return 0
    print(f"注释与文档字符串策略检查失败：发现 {len(found)} 处违规")
    for violation in found:
        print(f"  {violation.render()}")
    return 1


__all__ = [
    "ROOT",
    "Violation",
    "frontend_missing_jsdoc",
    "main",
    "python_missing_docstrings",
    "tracked_files",
    "violations",
]

if __name__ == "__main__":
    raise SystemExit(main())
