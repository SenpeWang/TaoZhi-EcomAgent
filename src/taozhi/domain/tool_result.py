"""工具执行结果领域对象：跨接口/应用共享的稳定回执。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal

ToolStatus = Literal["ok", "empty", "error", "timeout", "cancelled"]


@dataclass(frozen=True)
class ToolOutcome:
    """工具执行的客观结构化回执。"""

    tool_name: str
    status: ToolStatus
    dispatched: bool
    items: List[Dict[str, Any]] = field(default_factory=list)
    text_preview: str = ""
    data_count: int = 0
    elapsed: float = 0.0
    error_reason: str = ""
    error_code: str = ""
    error_category: str = ""
    retryable: bool = False
    channel_used: str = ""
    truncated: bool = False
    artifact_path: str = ""
    cache_hit: bool = False
