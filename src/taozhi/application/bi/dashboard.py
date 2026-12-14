"""工作台概览与经营指标看板的授权查询和结果汇总。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from taozhi.application.documents.service import list_documents
from taozhi.config import get_settings, load_config
from taozhi.domain import telemetry
from taozhi.domain.access import can_task
from taozhi.domain.entities import Principal

_DASHBOARD_METRICS = (
    "biz.gsv",
    "biz.order_count",
    "biz.refund_rate",
    "biz.gross_profit",
    "biz.low_stock_count",
    "biz.aftersales_count",
    "biz.gsv_daily",
)


def _as_float(val: Any) -> float | None:
    """把数值字段安全转换为有限浮点数，无法转换时返回 None。"""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def get_dashboard_summary(bi_store: Any, store: Any, p: Principal) -> dict[str, Any]:
    """汇总工作台文档、问答任务与模型/业务系统就绪度统计。"""
    docs = list_documents(store, p)
    with bi_store.connection() as c:
        jobs = bi_store.job_repo.list_ask_jobs(c, p.tenant_id)
        permitted = [r for r in jobs if can_task(p, r)]
        validity = bi_store.access.batch_sources_validity(c, p, permitted)
        visible = [r for r in permitted if validity.get(r["id"], False)]
    settings = get_settings()
    return {
        "documents": len(docs),
        "tasks": len(visible),
        "review": sum(r["state"] == "review" for r in visible),
        "completed": sum(r["state"] == "completed" for r in visible),
        "teams": [p.nodes[m["node_id"]]["name"] for m in p.memberships if m["role"] != "boss"],
        "model_ready": settings.has_llm,
        "business_ready": bool(settings.business_api_url and settings.business_api_token),
        "mode": load_config().mode,
    }


def get_bi_dashboard(bi_store: Any, p: Principal, days: int) -> dict[str, Any]:
    """执行指标语义层受控查询，构造数据中台经营看板视图。"""
    days = max(1, min(int(days), 365))
    metrics_by_key: dict[str, dict[str, Any]] = {}
    with bi_store.connection() as c:
        latest_order_at = bi_store.bi_repo.get_latest_order_at(c, p.tenant_id)
        for key in _DASHBOARD_METRICS:
            m = bi_store.bi_repo.get_published_metric_by_key(c, p.tenant_id, key)
            if m and bi_store.access.can_read_metric(c, p, m):
                metrics_by_key[key] = m

    def run(key: str, intent: dict | None = None) -> dict[str, Any] | None:
        """执行单个已授权指标的受控查询并组装看板卡片数据。"""
        m = metrics_by_key.get(key)
        if not m:
            return None
        try:
            cols, rows, meta = bi_store.metric_execution.execute_metric(p, m, intent or {})
            return {
                "columns": cols,
                "rows": bi_store.metric_execution.jsonable_rows(rows),
                "meta": meta,
                "name": m["name"],
                "unit": m["unit"],
                "level": m["level"],
                "description": m["description"],
            }
        except Exception as exc:
            telemetry.record_diagnostic("bi.metric", "skipped", exc)
            return None

    def total(block: dict[str, Any] | None) -> float | None:
        """汇总看板卡片最后一列的数值合计。"""
        if not block or not block.get("rows"):
            return None
        values = [num for r in block["rows"] if r and (num := _as_float(r[-1])) is not None]
        return round(sum(values), 2) if values else None

    window = {"time_range": {"days": days}}
    gsv, orders = run("biz.gsv", window), run("biz.order_count", window)
    rate, profit = run("biz.refund_rate", window), run("biz.gross_profit", window)
    low, aftersales = run("biz.low_stock_count"), run("biz.aftersales_count", window)
    trend = run("biz.gsv_daily", window)

    cards: dict[str, Any] = {
        "gsv_30d": total(gsv),
        "orders_30d": total(orders),
        "gross_profit_30d": total(profit),
        "low_stock": total(low),
        "aftersales_count": total(aftersales),
    }
    if rate and rate.get("rows"):
        valid_rate_rows = [
            (r[0], num)
            for r in rate["rows"]
            if len(r) >= 2 and (num := _as_float(r[-1])) is not None
        ]
        if valid_rate_rows:
            worst_channel, worst_val = max(valid_rate_rows, key=lambda pair: pair[1])
            cards["worst_refund_channel"] = {"channel": worst_channel, "rate": worst_val}
            cards["avg_refund_rate"] = round(
                sum(val for _, val in valid_rate_rows) / len(valid_rate_rows), 2
            )

    channel_gsv = None
    if gsv and gsv.get("rows"):
        agg: dict[str, float] = {}
        for r in gsv["rows"]:
            if len(r) < 2:
                continue
            val = _as_float(r[-1])
            if val is not None:
                agg[str(r[0])] = round(agg.get(str(r[0]), 0.0) + val, 2)
        if agg:
            channel_gsv = dict(sorted(agg.items(), key=lambda x: -x[1]))

    category_summary = None
    if gsv and gsv.get("rows"):
        cat_gsv: dict[str, float] = {}
        for r in gsv["rows"]:
            if len(r) < 3:
                continue
            val = _as_float(r[-1])
            if val is not None:
                cat_gsv[str(r[1])] = round(cat_gsv.get(str(r[1]), 0.0) + val, 2)
        cat_profit: dict[str, float] = {}
        if profit and profit.get("rows"):
            for r in profit["rows"]:
                if len(r) < 3:
                    continue
                val = _as_float(r[-1])
                if val is not None:
                    cat_profit[str(r[1])] = round(cat_profit.get(str(r[1]), 0.0) + val, 2)
        if cat_gsv:
            category_summary = [
                {
                    "category": cat,
                    "gsv": val,
                    "gross_profit": cat_profit.get(cat) if cat_profit else None,
                }
                for cat, val in sorted(cat_gsv.items(), key=lambda x: -x[1])
            ]

    return {
        "days": days,
        "latest_order_at": latest_order_at,
        "cards": cards,
        "trend": trend,
        "channel_gsv": channel_gsv,
        "category_summary": category_summary,
        "refund_rate": rate,
        "aftersales": aftersales,
        "low_stock": low,
        "gross_profit": profit,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
