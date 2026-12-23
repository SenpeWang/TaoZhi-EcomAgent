"""工具执行结果领域对象与业务幂等键生成（跨接口/应用共享的稳定回执）。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

ToolStatus = Literal["ok", "empty", "error", "timeout", "unknown", "cancelled"]

_VOLATILE_ARG_KEYS = frozenset({"timeout", "idempotency_key", "request_id", "call_id"})


def build_business_idempotency_key(
    *,
    tenant_id: str,
    scope_id: str,
    tool_name: str,
    business_args: Mapping[str, Any],
    exclude_keys: frozenset[str] = _VOLATILE_ARG_KEYS,
) -> str:
    """按业务操作生成确定性幂等键，严禁使用每次变化的调用 ID。"""
    filtered = {
        str(k): v for k, v in business_args.items() if str(k) not in exclude_keys and v is not None
    }
    canonical = json.dumps(
        {
            "tenant_id": str(tenant_id or ""),
            "scope_id": str(scope_id or ""),
            "tool_name": str(tool_name or ""),
            "args": filtered,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
    return f"idem_{digest}"


@dataclass(frozen=True)
class ToolOutcome:
    """工具执行的客观结构化回执。"""

    tool_name: str
    status: ToolStatus
    dispatched: bool
    items: list[dict[str, Any]] = field(default_factory=list)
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
    attempts: int = 1
    idempotency_key: str = ""
