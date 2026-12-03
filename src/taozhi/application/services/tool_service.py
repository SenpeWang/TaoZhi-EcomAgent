"""面向当前用户的库存、订单和企业资料查询工具。"""
from __future__ import annotations

from taozhi.domain.interfaces.services import get_services_store

from typing import Any

from taozhi.domain.entities import Principal
from taozhi.domain.errors import Denied


def execute_tool(p: Principal, *, name: str, query: str, identifier: str) -> dict[str, Any]:
    """执行前端直接调用的受控业务查询或企业文档检索工具。"""
    if name not in ("search_knowledge", "query_stock", "query_order"):
        raise Denied(f"未知工具 {name}", "UNKNOWN_TOOL", 400)
    if not query.strip() and name == "search_knowledge":
        raise Denied("资料检索需要非空查询词", "INVALID_TOOL_ARGUMENTS", 400)
    if name in ("query_stock", "query_order"):
        return get_services_store().business_gateway.lookup(p, "stock" if name == "query_stock" else "orders", identifier)


    with get_services_store().connection() as c:
        return {"items": get_services_store().retriever.search_documents(c, p, query, 8)}
