"""面向当前用户的库存、订单和企业资料查询工具（复用统一工具可观测与执行治理）。"""

from __future__ import annotations

from typing import Any

from taozhi.domain import telemetry
from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied


def execute_tool(
    store: Any, p: Principal, *, name: str, query: str, identifier: str
) -> dict[str, Any]:
    """执行前端直接调用的受控业务查询或企业文档检索工具。"""
    if name not in ("search_knowledge", "query_stock", "query_order"):
        raise Denied(f"未知工具 {name}", "UNKNOWN_TOOL", 400)
    if not query.strip() and name == "search_knowledge":
        raise Denied("资料检索需要非空查询词", "INVALID_TOOL_ARGUMENTS", 400)

    with telemetry.node_span(
        "api.execute_tool", "TOOL", {"tool.name": name, "tenant.id": p.tenant_id}
    ) as span:
        if name in ("query_stock", "query_order"):
            result = store.business_gateway.lookup(
                p, "stock" if name == "query_stock" else "orders", identifier
            )
            if span is not None:
                span.set_attribute("tool.available", bool(result.get("available")))
            return result

        with store.connection() as c:
            items = store.retriever.search_documents(c, p, query, 8)
        if span is not None:
            span.set_attribute("tool.result_count", len(items))
        return {"items": items}
