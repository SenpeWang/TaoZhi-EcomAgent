"""电商单品利润、FBA 跨境头程与落地成本精算工具（纯确定性财务公式）。"""

from __future__ import annotations

from typing import Any, Literal

from .exchange_rate import get_exchange_rate


def _resolve_fx(sell_ccy: str, cost_ccy: str, exchange_rate: float) -> tuple[float, str]:
    """解析真实汇率：同币种 1.0，显式传值直用，否则实时查询。"""
    if sell_ccy == cost_ccy:
        return 1.0, "identity"
    if exchange_rate > 0:
        return float(exchange_rate), "caller_provided"
    fx = get_exchange_rate(cost_ccy, sell_ccy)
    return float(fx["rate"]), str(fx["source"])


def _estimate_fba_fulfillment_usd(
    billable_weight_kg: float, length_cm: float, width_cm: float, height_cm: float
) -> tuple[str, float]:
    """按重量段与体积估算美国站 FBA 尾程配送费（美元）与尺寸分段。"""
    dims = sorted([max(0.0, length_cm), max(0.0, width_cm), max(0.0, height_cm)], reverse=True)
    is_oversize = dims[0] > 45.0 or dims[1] > 35.0 or dims[2] > 20.0 or billable_weight_kg > 9.0
    if not is_oversize:
        if billable_weight_kg <= 0.25:
            return "small_standard", 3.22
        if billable_weight_kg <= 0.5:
            return "large_standard_1lb", 3.86
        if billable_weight_kg <= 1.0:
            return "large_standard_2lb", 4.95
        if billable_weight_kg <= 2.0:
            return "large_standard_4lb", 6.10
        return "large_standard_heavy", round(6.10 + max(0.0, billable_weight_kg - 2.0) * 1.15, 2)
    return "oversize", round(9.73 + max(0.0, billable_weight_kg - 1.0) * 1.45, 2)


def calculate_unit_economics(
    selling_price: float,
    procurement_cost: float,
    mode: Literal["standard", "fba"] = "standard",
    selling_currency: str = "USD",
    procurement_currency: str = "CNY",
    exchange_rate: float = 0.0,
    shipping_cost: float = 0.0,
    platform_fee_rate: float = 0.15,
    ad_cost: float = 0.0,
    acos_rate: float = 0.0,
    return_rate: float = 0.03,
    unit_weight_kg: float = 0.3,
    length_cm: float = 20.0,
    width_cm: float = 15.0,
    height_cm: float = 5.0,
    freight_rate_per_kg: float = 6.0,
    duty_rate: float = 0.05,
    vat_rate: float = 0.0,
    fba_fulfillment_fee: float = 0.0,
    monthly_storage_fee: float = 0.15,
) -> dict[str, Any]:
    """统一核算标准单品或跨境 FBA 全链路的毛利、净利、ROI 与盈亏平衡售价。"""
    clean_mode = str(mode or "standard").strip().lower()
    if clean_mode not in ("standard", "fba"):
        raise ValueError("mode 仅支持 standard 或 fba")
    if selling_price <= 0:
        raise ValueError("selling_price 必须大于 0")
    if (
        procurement_cost < 0
        or shipping_cost < 0
        or ad_cost < 0
        or freight_rate_per_kg < 0
        or monthly_storage_fee < 0
        or exchange_rate < 0
        or fba_fulfillment_fee < 0
    ):
        raise ValueError("成本、费用与汇率参数不能为负数")
    if not 0 <= platform_fee_rate < 0.8 or not 0 <= acos_rate < 0.8 or not 0 <= return_rate < 0.5:
        raise ValueError("佣金、ACOS 与退货率超出合法区间")
    if not 0 <= duty_rate <= 1.0 or not 0 <= vat_rate <= 0.5:
        raise ValueError("关税与 VAT 税率超出合法区间")
    if clean_mode == "fba" and (
        unit_weight_kg <= 0 or length_cm <= 0 or width_cm <= 0 or height_cm <= 0
    ):
        raise ValueError("FBA 模式下重量与包装尺寸必须大于 0")

    sell_ccy = str(selling_currency or "USD").strip().upper()
    cost_ccy = str(procurement_currency or "CNY").strip().upper()
    fx_rate, fx_source = _resolve_fx(sell_ccy, cost_ccy, exchange_rate)

    sell_val = float(selling_price)
    unit_cost = float(procurement_cost) * fx_rate
    platform_fee = sell_val * float(platform_fee_rate)
    return_loss = sell_val * float(return_rate)
    fixed_ad = float(ad_cost) if ad_cost > 0 else 0.0
    ad_spend = fixed_ad if ad_cost > 0 else sell_val * float(acos_rate)
    acos_ratio = 0.0 if ad_cost > 0 else float(acos_rate)

    if clean_mode == "standard":
        landed_cost = unit_cost + float(shipping_cost)
        gross_profit = sell_val - landed_cost - platform_fee
        net_profit = gross_profit - ad_spend - return_loss
        invested = landed_cost + ad_spend
        contribution_ratio = 1.0 - float(platform_fee_rate) - acos_ratio - float(return_rate)
        breakeven_price = (
            (landed_cost + fixed_ad) / contribution_ratio if contribution_ratio > 0 else 0.0
        )
        max_cpa = max(0.0, gross_profit - return_loss)
        return {
            "mode": "standard",
            "currency": sell_ccy,
            "selling_price": round(sell_val, 4),
            "fx_rate_used": round(fx_rate, 6),
            "fx_source": fx_source,
            "unit_cost": round(unit_cost, 4),
            "landed_cost": round(landed_cost, 4),
            "platform_fee": round(platform_fee, 4),
            "ad_spend": round(ad_spend, 4),
            "return_loss": round(return_loss, 4),
            "gross_profit": round(gross_profit, 4),
            "net_profit": round(net_profit, 4),
            "gross_margin_pct": round((gross_profit / sell_val) * 100.0, 2),
            "net_margin_pct": round((net_profit / sell_val) * 100.0, 2),
            "roi_pct": round(((net_profit / invested) * 100.0) if invested > 0 else 0.0, 2),
            "breakeven_price": round(breakeven_price, 4),
            "max_cpa": round(max_cpa, 4),
            "size_tier": None,
            "volumetric_weight_kg": None,
            "billable_weight_kg": None,
            "first_leg_freight": None,
            "customs_duty": None,
            "vat_amount": None,
            "fba_fulfillment_fee": None,
            "monthly_storage_fee": None,
        }

    volumetric_weight_kg = (float(length_cm) * float(width_cm) * float(height_cm)) / 5000.0
    billable_weight_kg = max(float(unit_weight_kg), volumetric_weight_kg)
    first_leg_freight = billable_weight_kg * float(freight_rate_per_kg)
    customs_duty = unit_cost * float(duty_rate)
    vat_amount = sell_val * float(vat_rate)
    size_tier, estimated_fba = _estimate_fba_fulfillment_usd(
        billable_weight_kg, length_cm, width_cm, height_cm
    )
    fba_fee = float(fba_fulfillment_fee) if fba_fulfillment_fee > 0 else estimated_fba

    landed_cost = unit_cost + first_leg_freight + customs_duty
    gross_profit = (
        sell_val - landed_cost - fba_fee - float(monthly_storage_fee) - platform_fee - vat_amount
    )
    net_profit = gross_profit - ad_spend - return_loss
    contribution_ratio = (
        1.0 - float(platform_fee_rate) - float(vat_rate) - acos_ratio - float(return_rate)
    )
    fixed_cost = landed_cost + fba_fee + float(monthly_storage_fee) + fixed_ad
    breakeven_price = fixed_cost / contribution_ratio if contribution_ratio > 0 else 0.0
    max_cpa = max(0.0, gross_profit - return_loss)
    return {
        "mode": "fba",
        "currency": sell_ccy,
        "selling_price": round(sell_val, 4),
        "fx_rate_used": round(fx_rate, 6),
        "fx_source": fx_source,
        "unit_cost": round(unit_cost, 4),
        "landed_cost": round(landed_cost, 4),
        "platform_fee": round(platform_fee, 4),
        "ad_spend": round(ad_spend, 4),
        "return_loss": round(return_loss, 4),
        "gross_profit": round(gross_profit, 4),
        "net_profit": round(net_profit, 4),
        "gross_margin_pct": round((gross_profit / sell_val) * 100.0, 2),
        "net_margin_pct": round((net_profit / sell_val) * 100.0, 2),
        "roi_pct": round(((net_profit / landed_cost) * 100.0) if landed_cost > 0 else 0.0, 2),
        "breakeven_price": round(breakeven_price, 4),
        "max_cpa": round(max_cpa, 4),
        "size_tier": size_tier,
        "volumetric_weight_kg": round(volumetric_weight_kg, 3),
        "billable_weight_kg": round(billable_weight_kg, 3),
        "first_leg_freight": round(first_leg_freight, 4),
        "customs_duty": round(customs_duty, 4),
        "vat_amount": round(vat_amount, 4),
        "fba_fulfillment_fee": round(fba_fee, 4),
        "monthly_storage_fee": round(float(monthly_storage_fee), 4),
    }
