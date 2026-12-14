"""业务合成数据生成器（确定性、可复现、来源可审计）。

用法：.venv/bin/python scripts/seed_business_data.py
可选参数：--anchor-date YYYY-MM-DD（默认使用当前 UTC 日期作为窗口终点）

设计原则（生产级学习项目）：
- 固定随机种子 SEED，同一锚定日期重跑结果完全一致；
- 默认以运行当日为终点向前生成 183 天订单流水，保证近 7/30/90 日看板持续有真实数据；
- 数据形态贴近真实手机配件电商：渠道权重、周末效应、618/国庆/双十一大促脉冲、
  售后原因分布，并埋入一个可归因的异常钩子（拼多多渠道钢化膜近 25 天退货率异常，
  供 ChatBI 归因分析演示）；
- 金额一律 minor units（分）；只清空本组合成表（按租户），不触碰工作台自身数据。
"""

import argparse
import hashlib
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from taozhi.infrastructure.persistence import business_data_repo

SEED = 20261015
DAYS_BACK = 183
BASE_DAILY = 52

CHANNELS = [
    ("tmall", "天猫", 0.35),
    ("jd", "京东", 0.25),
    ("pdd", "拼多多", 0.20),
    ("douyin", "抖音", 0.15),
    ("wxapp", "微信小程序", 0.05),
]
PRODUCTS = [
    (
        "SPU-MEM-IP15",
        "iPhone 15 系列高清钢化膜",
        "钢化膜",
        850,
        [("黑边全覆盖", 3990), ("高清裸边", 3690)],
    ),
    ("SPU-MEM-IP15PM", "iPhone 15 Pro Max 防窥膜", "钢化膜", 1200, [("防窥版", 4990)]),
    ("SPU-CASE-M60", "Mate 60 磁吸保护壳", "手机壳", 1500, [("曜金黑", 6900), ("釉白色", 6900)]),
    (
        "SPU-CASE-UNI",
        "通用液态硅胶手机壳",
        "手机壳",
        900,
        [("黑色", 3900), ("雾蓝", 3900), ("樱粉", 3900)],
    ),
    ("SPU-PAD-IPPRO", "iPad Pro 类纸膜", "平板膜", 1800, [("12.9 英寸", 7900), ("11 英寸", 7900)]),
    ("SPU-CHG-65W", "65W 氮化镓充电器", "充电器", 3800, [("单口", 12900), ("双口", 14900)]),
    ("SPU-CBL-C240", "Type-C 240W 编织数据线", "数据线", 650, [("1 米", 2500), ("2 米", 2900)]),
    ("SPU-HDR-CAR", "磁吸车载支架", "车载支架", 1400, [("出风口版", 5900)]),
]
STATUS_W = [
    ("pending", 0.02),
    ("paid", 0.04),
    ("shipped", 0.05),
    ("delivered", 0.07),
    ("completed", 0.78),
    ("cancelled", 0.04),
]
REFUND_BASE = 0.055
ANOMALY = {"channel": "pdd", "spu": "SPU-MEM-IP15", "days": 25, "rate": 0.30}
AS_REASONS = ["质量问题", "尺寸不符", "物流破损", "七天无理由", "描述不符"]
AS_REASONS_ANOMALY = ["质量问题", "质量问题", "质量问题", "物流破损", "七天无理由"]
AS_TYPE_BY = {
    "质量问题": ("return", "refund"),
    "尺寸不符": ("exchange", "refund"),
    "物流破损": ("refund", "return"),
    "七天无理由": ("refund", "return"),
    "描述不符": ("refund", "exchange"),
}
LOW_STOCK = {
    "SPU-CHG-65W/双口": ("华东仓", 120, 300),
    "SPU-CBL-C240/1 米": ("华南仓", 80, 250),
    "SPU-MEM-IP15PM/防窥版": ("华东仓", 45, 200),
}


def _id(prefix: str, seq: int) -> str:
    """按前缀与序号生成确定性的业务主键。

    Args:
        prefix: 主键前缀。
        seq: 序号。

    Returns:
        确定性的主键字符串。
    """
    return prefix + "_" + hashlib.sha256(f"seed:{seq}".encode()).hexdigest()[:24]


def _promo_factor(day: datetime) -> float:
    """返回指定日期的促销系数，覆盖周末与 618、国庆、双十一脉冲。

    Args:
        day: 待计算的日期。

    Returns:
        销量放大系数。
    """
    md = (day.month, day.day)
    if (6, 12) <= md <= (6, 18):
        return 2.6
    if (10, 1) <= md <= (10, 6):
        return 1.7
    if (11, 1) <= md <= (11, 11):
        return 2.2
    if (8, 25) <= md <= (9, 5):
        return 1.35
    return 1.25 if day.weekday() >= 5 else 1.0


def _parse_anchor_date(argv: list[str] | None = None) -> datetime:
    """解析滚动窗口终点日期（UTC 零点），默认取运行当日。"""
    parser = argparse.ArgumentParser(description="生成确定性电商经营合成数据")
    parser.add_argument("--anchor-date", help="窗口终点日期 YYYY-MM-DD（默认今日 UTC）")
    args = parser.parse_args(argv)
    if args.anchor_date:
        return datetime.strptime(args.anchor_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def main(argv: list[str] | None = None) -> int:
    """生成确定性的订单、售后与库存合成数据，并打印规模与异常钩子。

    Args:
        argv: 可选的命令行参数列表。

    Returns:
        0 表示成功，1 表示缺少租户或组织数据。
    """
    end_day = _parse_anchor_date(argv)
    now_utc = datetime.now(timezone.utc)
    anomaly_since = end_day - timedelta(days=int(ANOMALY["days"]))
    context = business_data_repo.load_seed_context()
    if context is None:
        print("未找到租户")
        return 1
    tid = context["tenant_id"]
    owner_ids, node_ids = context["owner_ids"], context["node_ids"]
    if not owner_ids or not node_ids:
        print("缺用户/组织节点，请先初始化组织架构")
        return 1

    rng = random.Random(SEED)
    ch_rows, sku_index = [], {}
    for i, (code, name, _) in enumerate(CHANNELS):
        ch_rows.append((_id("ch", i), tid, code, name))
    ch_ids = {r[2]: r[0] for r in ch_rows}

    product_rows, sku_rows, seq = [], [], 0
    for spu_code, spu_name, cat, cost, specs in PRODUCTS:
        spu_id = _id("spu", seq)
        seq += 1
        product_rows.append((spu_id, spu_code, spu_name, cat, cost, max(p for _, p in specs)))
        for spec, price in specs:
            sku_id = _id("sku", seq)
            seq += 1
            sku_rows.append((sku_id, tid, spu_id, f"{spu_code}/{spec}", spec, price, cost))
            sku_index[f"{spu_code}/{spec}"] = {
                "id": sku_id,
                "spu": spu_code,
                "cat": cat,
                "price": price,
                "cost": cost,
                "spu_name": spu_name,
            }

    start = end_day - timedelta(days=DAYS_BACK - 1)
    codes, weights = [x[0] for x in CHANNELS], [x[2] for x in CHANNELS]
    o_rows, as_rows, seq, order_no_n = [], [], 0, 0
    for d in range(DAYS_BACK):
        day = start + timedelta(days=d)
        for _ in range(int(BASE_DAILY * _promo_factor(day) * (1 + rng.uniform(-0.12, 0.12)))):
            seq += 1
            ch = rng.choices(codes, weights=weights)[0]
            sku = sku_index[rng.choice(list(sku_index))]
            qty = rng.choices([1, 2, 3], weights=[0.85, 0.12, 0.03])[0]
            amount, cost = sku["price"] * qty, sku["cost"] * qty
            st = rng.choices([s for s, _ in STATUS_W], weights=[w for _, w in STATUS_W])[0]
            ts = day.replace(
                hour=rng.randint(8, 23),
                minute=rng.randint(0, 59),
                second=rng.randint(0, 59),
                microsecond=0,
            )
            if ts > now_utc and d == DAYS_BACK - 1:
                ts = now_utc - timedelta(minutes=rng.randint(1, 180))
            is_anom = (
                ch == ANOMALY["channel"] and sku["spu"] == ANOMALY["spu"] and ts >= anomaly_since
            )
            if st in ("shipped", "delivered", "completed") and (
                rng.random() < (ANOMALY["rate"] if is_anom else REFUND_BASE)
            ):
                st = "refunded"
            oid = _id("ord", seq)
            order_no_n += 1
            paid_at = ts if st != "pending" else None
            o_rows.append(
                (
                    oid,
                    tid,
                    f"TD{ts:%Y%m%d}{order_no_n:05d}",
                    ch_ids[ch],
                    sku["id"],
                    qty,
                    amount,
                    cost,
                    st,
                    rng.choice(node_ids),
                    rng.choice(owner_ids),
                    ts,
                    paid_at,
                )
            )
            if st == "refunded":
                reasons = AS_REASONS_ANOMALY if is_anom else AS_REASONS
                reason = rng.choice(reasons)
                at = rng.choices(AS_TYPE_BY[reason], weights=[0.6, 0.4])[0]
                ast = rng.choices(
                    ["resolved", "pending", "approved", "rejected"],
                    weights=[0.82, 0.10, 0.05, 0.03],
                )[0]
                res = (
                    min(ts + timedelta(days=rng.randint(1, 7)), now_utc)
                    if ast == "resolved"
                    else None
                )
                as_rows.append(
                    (_id("as", len(as_rows) + 1), tid, oid, at, reason, amount, ast, ts, res)
                )

    st_rows = []
    for code, sku in sku_index.items():
        for wh in ("华东仓", "华南仓"):
            low = LOW_STOCK.get(code)
            qty, safety = (
                (low[1], low[2]) if low and low[0] == wh else (rng.randint(200, 3000), 300)
            )
            st_rows.append((tid, sku["id"], wh, qty, safety))

    stats = business_data_repo.replace_business_data(
        tenant_id=tid,
        channels=ch_rows,
        products=product_rows,
        skus=sku_rows,
        orders=o_rows,
        after_sales=as_rows,
        stock=st_rows,
        anomaly_since=anomaly_since,
    )
    print(
        f"合成数据完成（{start:%Y-%m-%d} ~ {end_day:%Y-%m-%d}）：SKU {len(sku_rows)} / "
        f"订单 {stats['order_count']}（GMV ¥{stats['gmv_minor'] / 100:,.0f}）/ "
        f"售后 {stats['after_sales_count']}"
    )
    print(
        f"异常钩子（近 {ANOMALY['days']} 天）：pdd 钢化膜退款单 "
        f"{stats['refunded']}/{stats['total']} = "
        f"{100 * stats['refunded'] / max(1, stats['total']):.1f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
