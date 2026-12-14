"""ChatBI 自然语言指标意图识别与语义层维度解析。"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from taozhi.domain.ranking import tokenize_zh

_FUTURE_PERIOD_RE = re.compile(r"明年|下个月|下月|下季度|下个季度|未来\s*\d+\s*[天周月年]")
_YEAR_RE = re.compile(r"(20\d{2})\s*年")

_DATA_KEYWORDS = re.compile(
    "销售额|销量|GMV|营业额|成交|订单量|单量|退货率|退款率|售后率|售后工单|退换货数量"
    "|毛利|利润|采购成本|进货成本|进货额|底价|库存|补货|日销售|趋势|客单价"
    "|有多少|多少个|多少单|卖了多少|赚了多少|分布"
)


def has_future_period(q: str) -> bool:
    """判断问句是否包含明确未来年份或未来时间窗，避免误走历史经营指标口径。"""
    if _FUTURE_PERIOD_RE.search(q):
        return True
    current_year = date.today().year
    return any(int(match) > current_year for match in _YEAR_RE.findall(q))


def _parse_time_range(q: str) -> dict | None:
    """从自然语言问句中解析受控查询时间窗口；明确未来时段返回 None。"""
    if has_future_period(q):
        return None
    m = re.search(r"近\s*(\d+)\s*天", q)
    if m:
        return {"days": max(1, min(int(m.group(1)), 365))}
    if re.search("本周|这一周|这周|近一周|最近一周|上周", q):
        return {"days": 7}
    if re.search("近两周|最近两周", q):
        return {"days": 14}
    if re.search("本月|这个月|近一月|最近一月", q):
        return {"days": 30}
    if re.search("近三月|最近三月|这个季度", q):
        return {"days": 90}
    if re.search("今年|近半年|最近半年", q):
        return {"days": 183}
    return {"days": 30}


def _intent_of(store: Any, conn: Any, p: Any, m: dict, q: str) -> dict | None:
    """由命中指标构造受控执行意图（维度过滤从 DB 动态识别 + 时间范围）。"""
    time_range = _parse_time_range(q)
    if time_range is None:
        return None
    dims = set(m["dimensions"])
    filters = {}
    channels, categories = store.bi_repo.load_bi_dimensions(conn, p.tenant_id)
    for word in sorted(channels, key=len, reverse=True):
        if word in q and "channel_name" in dims:
            filters["channel_name"] = channels[word]
            break
    for cat in categories:
        if cat in q and "category" in dims:
            filters["category"] = cat
            break
    return {
        "metric_key": m["metric_key"],
        "intent": {"metric_key": m["metric_key"], "filters": filters, "time_range": time_range},
        "metric_id": m["id"],
        "metric_name": m["name"],
        "metric_level": m["level"],
    }


def may_request_metric(question: str) -> bool:
    """在打开指标数据库连接前判定是否需要进行语义层匹配。"""
    return bool(_DATA_KEYWORDS.search(question))


def detect_data_intent(store: Any, conn: Any, p: Any, q: str) -> dict | None:
    """识别问数意图：别名强匹配（含越权检测）→ 词重叠弱匹配（阈值门控）。"""
    if has_future_period(q) or not may_request_metric(q):
        return None
    all_m = store.bi_repo.list_published_metrics(conn, p.tenant_id)
    if not all_m:
        return None
    visible = store.metric_execution.list_metrics(conn, p)
    visible_ids = {m["id"] for m in visible}
    strong = []
    for m in all_m:
        names = [m["name"]] + [a for a in (m["aliases"] or []) if a]
        hit = next((n for n in sorted(names, key=len, reverse=True) if n in q), None)
        if hit:
            strong.append((len(hit), m))
    if strong:
        strong.sort(key=lambda x: -x[0])
        _, m = strong[0]
        if m["id"] not in visible_ids:
            return {
                "denied": True,
                "reason": f"「{m['name']}」是受限指标（密级 L{m['level']}），您当前的角色无权查看。如需访问请联系指标负责人申请授权。",
            }
        return _intent_of(store, conn, p, m, q)

    terms = set(tokenize_zh(q))
    scored = []
    for m in visible:
        toks = set(
            tokenize_zh(
                m["metric_key"]
                + " "
                + m["name"]
                + " "
                + " ".join(m["aliases"])
                + " "
                + m["description"]
            )
        )
        score = len(terms & toks) / max(1, len(terms))
        if score >= 0.4:
            scored.append((score, m))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    return _intent_of(store, conn, p, scored[0][1], q)
