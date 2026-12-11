"""智能体工作区溢出产物受控回读工具（严格路径边界锁定与行区间分页）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from taozhi.domain.errors import Denied
from taozhi.domain.tool_context import current_workspace_root


def read_workspace_artifact(
    artifact_path: str,
    offset_lines: int = 0,
    limit_lines: int = 80,
    keyword: str = "",
    max_chars: int = 4000,
) -> Dict[str, Any]:
    """分页或按关键词回读智能体工作区中的溢出工具产物文件。"""
    root = current_workspace_root()
    if root is None:
        raise Denied("当前上下文未挂载工作区，无法读取产物文件", "WORKSPACE_UNAVAILABLE", 403)
    raw_path = str(artifact_path or "").strip()
    if not raw_path:
        raise ValueError("artifact_path 不能为空")

    candidate = Path(raw_path)
    resolved = (candidate if candidate.is_absolute() else (root / candidate)).resolve()
    if resolved != root and root not in resolved.parents:
        raise Denied("禁止越界读取工作区外部文件", "PATH_OUT_OF_SCOPE", 403)
    if not resolved.is_file():
        return {
            "artifact_path": raw_path,
            "exists": False,
            "total_lines": 0,
            "returned_lines": 0,
            "content": "",
            "truncated": False,
            "source": "workspace-artifact",
        }

    all_lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    needle = str(keyword or "").strip().lower()
    if needle:
        indexed = [(idx + 1, line) for idx, line in enumerate(all_lines) if needle in line.lower()]
    else:
        indexed = [(idx + 1, line) for idx, line in enumerate(all_lines)]

    start = max(0, int(offset_lines))
    count = max(1, min(int(limit_lines), 300))
    char_limit = max(200, min(int(max_chars), 16000))
    sliced = indexed[start : start + count]

    rendered: List[str] = []
    used = 0
    truncated = (start + count) < len(indexed)
    for line_no, text in sliced:
        formatted = f"L{line_no}: {text}"
        if used + len(formatted) + 1 > char_limit and rendered:
            truncated = True
            break
        rendered.append(formatted)
        used += len(formatted) + 1

    content = "\n".join(rendered)[:char_limit]
    return {
        "artifact_path": str(resolved.relative_to(root)),
        "exists": True,
        "total_lines": len(all_lines),
        "returned_lines": len(rendered),
        "content": content,
        "truncated": truncated,
        "source": "workspace-artifact",
    }
