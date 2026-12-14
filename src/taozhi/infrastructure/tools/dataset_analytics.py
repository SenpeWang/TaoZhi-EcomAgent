"""确定性多维数据集统计与二维利润敏感性矩阵工具（杜绝大模型算术幻觉）。"""

from __future__ import annotations

import math
from typing import Any


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """对已排序非空浮点数列表按线性插值计算分位数。"""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * pct
    low = int(math.floor(pos))
    high = int(math.ceil(pos))
    if low == high:
        return sorted_vals[low]
    frac = pos - low
    return sorted_vals[low] * (1.0 - frac) + sorted_vals[high] * frac


def _summarize_numbers(values: list[float]) -> dict[str, Any]:
    """返回最小值、P25、中位数、均值、P75 与最大值。"""
    if not values:
        return {
            "count": 0,
            "min": None,
            "p25": None,
            "median": None,
            "mean": None,
            "p75": None,
            "max": None,
        }
    s = sorted(values)
    return {
        "count": len(s),
        "min": round(s[0], 4),
        "p25": round(_percentile(s, 0.25), 4),
        "median": round(_percentile(s, 0.5), 4),
        "mean": round(sum(s) / len(s), 4),
        "p75": round(_percentile(s, 0.75), 4),
        "max": round(s[-1], 4),
    }


def _to_float(val: Any) -> float | None:
    """安全抽取有限实数（排除 bool 与 NaN/Inf）。"""
    if isinstance(val, bool) or val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def analyze_dataset(
    records: list[dict[str, Any]],
    metric_field: str = "price_value",
    group_by: str = "",
    selling_prices: list[float] | None = None,
    unit_costs: list[float] | None = None,
    platform_fee_rate: float = 0.15,
    shipping_cost: float = 0.0,
    acos_rate: float = 0.12,
    return_rate: float = 0.03,
) -> dict[str, Any]:
    """对采集到的竞品/货源/经营指标记录执行确定性分位数统计与二维利润敏感性推演。"""
    if not isinstance(records, list):
        raise ValueError("records 必须是对象数组")
    field = str(metric_field or "price_value").strip()
    all_vals: list[float] = []
    groups: dict[str, list[float]] = {}
    group_col = str(group_by or "").strip()

    for item in records:
        if not isinstance(item, dict):
            continue
        val = _to_float(item.get(field))
        if val is None:
            continue
        all_vals.append(val)
        if group_col:
            g_key = str(item.get(group_col) or "unknown").strip() or "unknown"
            groups.setdefault(g_key, []).append(val)

    group_stats = {key: _summarize_numbers(vals) for key, vals in sorted(groups.items())}

    sensitivity_matrix: list[dict[str, Any]] = []
    if selling_prices and unit_costs:
        for price in selling_prices[:10]:
            p = _to_float(price)
            if p is None or p <= 0:
                continue
            for cost in unit_costs[:10]:
                c = _to_float(cost)
                if c is None or c < 0:
                    continue
                landed = c + max(0.0, float(shipping_cost))
                fee = p * float(platform_fee_rate)
                ad = p * float(acos_rate)
                ret = p * float(return_rate)
                net = p - landed - fee - ad - ret
                margin_pct = (net / p) * 100.0
                roi_pct = ((net / landed) * 100.0) if landed > 0 else 0.0
                sensitivity_matrix.append(
                    {
                        "selling_price": round(p, 4),
                        "unit_cost": round(c, 4),
                        "net_profit": round(net, 4),
                        "net_margin_pct": round(margin_pct, 2),
                        "roi_pct": round(roi_pct, 2),
                    }
                )

    return {
        "metric_field": field,
        "total_records": len(records),
        "summary": _summarize_numbers(all_vals),
        "groups": group_stats,
        "sensitivity_matrix": sensitivity_matrix,
        "source": "deterministic-analytics",
    }
