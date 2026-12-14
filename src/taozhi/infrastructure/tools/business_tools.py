"""受控企业内部经营指标与库存/订单快照查询 MCP 工具。"""

from __future__ import annotations

from typing import Any

from taozhi.domain.errors import Denied
from taozhi.domain.ranking import tokenize_zh
from taozhi.domain.tool_context import current_tool_principal
from taozhi.infrastructure.business_gateway import lookup as lookup_business_record
from taozhi.infrastructure.persistence.access_repo import can_read_metric
from taozhi.infrastructure.persistence.bi_repo import get_published_metric_by_key
from taozhi.infrastructure.persistence.database import database_connection
from taozhi.infrastructure.persistence.metric_execution import (
    execute_metric,
    jsonable_rows,
    list_metrics,
)


def _require_principal() -> Any:
    """读取当前主体权限，未绑定时立即拒绝越权访问。"""
    principal = current_tool_principal()
    if principal is None:
        raise Denied("未绑定执行主体权限，禁止访问企业内部数据", "AUTH_REQUIRED", 403)
    return principal


def list_business_metrics(limit: int = 30) -> list[dict[str, Any]]:
    """列出当前主体有权查询的已发布经营指标目录。"""
    principal = _require_principal()
    safe_limit = max(1, min(int(limit), 100))
    with database_connection() as conn:
        visible = list_metrics(conn, principal)
    return [
        {
            "metric_key": str(m.get("metric_key") or ""),
            "name": str(m.get("name") or ""),
            "unit": str(m.get("unit") or ""),
            "level": int(m.get("level") or 1),
            "dimensions": [str(d) for d in (m.get("dimensions") or [])],
            "aliases": [str(a) for a in (m.get("aliases") or [])],
            "source": "enterprise-bi",
        }
        for m in visible[:safe_limit]
    ]


def query_business_metrics(
    query: str = "",
    metric_key: str = "",
    days: int = 30,
    limit: int = 20,
    start_date: str = "",
    end_date: str = "",
    filters: dict[str, str] | None = None,
) -> dict[str, Any]:
    """在权限控制下查询企业已发布经营指标，支持维度过滤与自定义起止日期。"""
    principal = _require_principal()
    clean_key = str(metric_key or "").strip()
    clean_query = str(query or "").strip()
    if not clean_key and not clean_query:
        raise ValueError("query 与 metric_key 至少提供一项")

    safe_days = max(1, min(int(days), 365))
    safe_limit = max(1, min(int(limit), 100))

    with database_connection() as conn:
        metric: dict | None = None
        if clean_key:
            metric = get_published_metric_by_key(conn, principal.tenant_id, clean_key)
            if not metric or not can_read_metric(conn, principal, metric):
                raise Denied(f"指标 {clean_key} 不存在或当前角色无权查看", "METRIC_FORBIDDEN", 403)
        else:
            visible = list_metrics(conn, principal)
            terms = set(tokenize_zh(clean_query))
            scored: list[tuple[float, dict]] = []
            for item in visible:
                haystack = " ".join(
                    [
                        str(item.get("metric_key") or ""),
                        str(item.get("name") or ""),
                        " ".join(item.get("aliases") or []),
                    ]
                )
                if item.get("name") and str(item["name"]) in clean_query:
                    scored.append((2.0, item))
                    continue
                overlap = len(terms & set(tokenize_zh(haystack))) / max(1, len(terms))
                if overlap >= 0.25:
                    scored.append((overlap, item))
            if not scored:
                return {
                    "metric_key": "",
                    "metric_name": "",
                    "unit": "",
                    "level": 1,
                    "columns": [],
                    "rows": [],
                    "row_count": 0,
                    "source": "enterprise-bi",
                }
            scored.sort(key=lambda pair: -pair[0])
            metric = scored[0][1]

    time_range: dict[str, Any] = {"days": safe_days}
    if str(start_date or "").strip() and str(end_date or "").strip():
        time_range = {"start": str(start_date).strip(), "end": str(end_date).strip()}

    clean_filters = {
        str(k).strip(): str(v).strip()
        for k, v in (filters or {}).items()
        if str(k).strip() and v is not None
    }

    cols, rows, meta = execute_metric(
        principal,
        metric,
        {"metric_key": metric["metric_key"], "filters": clean_filters, "time_range": time_range},
        max_rows=safe_limit,
    )
    return {
        "metric_key": str(meta["metric_key"]),
        "metric_name": str(meta["name"]),
        "unit": str(meta.get("unit") or ""),
        "level": int(meta.get("level") or 1),
        "columns": [str(c) for c in cols],
        "rows": jsonable_rows(rows)[:safe_limit],
        "row_count": len(rows[:safe_limit]),
        "source": "enterprise-bi",
    }


def query_internal_inventory(kind: str, identifier: str) -> dict[str, Any]:
    """在权限控制下查询企业内部单品实时库存/售价或订单状态快照。"""
    principal = _require_principal()
    clean_kind = str(kind or "").strip()
    clean_id = str(identifier or "").strip()
    if clean_kind not in ("stock", "orders"):
        raise ValueError("kind 仅支持 stock 或 orders")
    if not clean_id:
        raise ValueError("identifier 不能为空")
    snapshot = lookup_business_record(principal, clean_kind, clean_id)
    return {
        "kind": clean_kind,
        "identifier": clean_id,
        "available": bool(snapshot.get("available")),
        "record": dict(snapshot.get("record") or {}),
        "reason": str(snapshot.get("message") or snapshot.get("reason") or ""),
        "source": "enterprise-business-gateway",
    }
