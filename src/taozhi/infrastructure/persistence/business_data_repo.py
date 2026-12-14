"""经营合成数据仓储：批量清空与写入渠道、商品、SKU、订单、售后与库存。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one


def load_seed_context() -> dict | None:
    """读取首个租户及播种所需的用户、组织节点标识。

    Returns:
        含 tenant_id/owner_ids/node_ids 的字典；无租户时返回 None。
    """
    with database_connection() as conn:
        tenant = fetch_one(conn, "SELECT id FROM tenants ORDER BY created_at LIMIT 1")
        if not tenant:
            return None
        tenant_id = tenant["id"]
        owner_ids = [
            row["id"]
            for row in fetch_all(
                conn,
                "SELECT id FROM users WHERE tenant_id=%s AND username IN ('leader','staff')",
                (tenant_id,),
            )
        ]
        node_ids = [
            row["id"]
            for row in fetch_all(
                conn,
                "SELECT id FROM org_nodes WHERE tenant_id=%s AND name IN ('店铺运营组','售前客服组')",
                (tenant_id,),
            )
        ]
        return {"tenant_id": tenant_id, "owner_ids": owner_ids, "node_ids": node_ids}


def _executemany(conn: Any, statement: str, rows: list, batch: int = 500) -> None:
    """按批执行 executemany 写入数据行。

    Args:
        conn: 数据库连接。
        statement: 插入语句。
        rows: 待写入的数据行。
        batch: 每批行数。
    """
    with conn.cursor() as cursor:
        for start in range(0, len(rows), batch):
            cursor.executemany(statement, rows[start : start + batch])


def replace_business_data(
    *,
    tenant_id: str,
    channels: list[tuple],
    products: list[tuple],
    skus: list[tuple],
    orders: list[tuple],
    after_sales: list[tuple],
    stock: list[tuple],
    anomaly_since: datetime,
) -> dict:
    """在单事务内清空并按顺序重建组合成表，返回规模与异常钩子统计。

    Args:
        tenant_id: 租户标识。
        channels: 渠道行。
        products: 商品行。
        skus: SKU 行。
        orders: 订单行。
        after_sales: 售后行。
        stock: 库存行。
        anomaly_since: 异常钩子统计窗口起点。

    Returns:
        含 sku_count/order_count/gmv_minor/after_sales_count/refunded/total 的统计字典。
    """
    with database_connection() as conn:
        for statement in (
            "DELETE FROM after_sales WHERE tenant_id=%s",
            "DELETE FROM orders WHERE tenant_id=%s",
            "DELETE FROM stock WHERE tenant_id=%s",
            "DELETE FROM skus WHERE tenant_id=%s",
            "DELETE FROM products WHERE tenant_id=%s",
            "DELETE FROM channels WHERE tenant_id=%s",
        ):
            conn.execute(statement, (tenant_id,))
        _executemany(
            conn, "INSERT INTO channels(id,tenant_id,code,name) VALUES(%s,%s,%s,%s)", channels
        )
        for spu_id, spu_code, spu_name, category, cost, list_price in products:
            conn.execute(
                """INSERT INTO products(id,tenant_id,spu_code,name,category,cost_minor,list_price_minor)
                VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (spu_id, tenant_id, spu_code, spu_name, category, cost, list_price),
            )
        _executemany(
            conn,
            "INSERT INTO skus(id,tenant_id,spu_id,sku_code,spec,price_minor,cost_minor) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s)",
            skus,
        )
        _executemany(
            conn,
            """INSERT INTO orders(id,tenant_id,order_no,channel_id,sku_id,qty,amount_minor,
              cost_minor,status,node_id,owner_id,created_at,paid_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            orders,
        )
        _executemany(
            conn,
            """INSERT INTO after_sales(id,tenant_id,order_id,type,reason,amount_minor,
              status,created_at,resolved_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            after_sales,
        )
        _executemany(
            conn,
            "INSERT INTO stock(tenant_id,sku_id,warehouse,qty,safety_qty) VALUES(%s,%s,%s,%s,%s)",
            stock,
        )
        conn.execute("ANALYZE orders, after_sales, stock")
        gmv = sum(
            row["amount_minor"]
            for row in conn.execute(
                "SELECT amount_minor FROM orders WHERE tenant_id=%s AND status<>'cancelled'",
                (tenant_id,),
            ).fetchall()
        )
        order_count = conn.execute(
            "SELECT count(*) AS n FROM orders WHERE tenant_id=%s", (tenant_id,)
        ).fetchone()["n"]
        after_sales_count = conn.execute(
            "SELECT count(*) AS n FROM after_sales WHERE tenant_id=%s", (tenant_id,)
        ).fetchone()["n"]
        anomaly = conn.execute(
            """SELECT count(*) FILTER (WHERE o.status='refunded') AS refunded, count(*) AS total
              FROM orders o JOIN skus s ON s.id=o.sku_id JOIN channels c2 ON c2.id=o.channel_id
              WHERE o.tenant_id=%s AND c2.code='pdd' AND s.sku_code LIKE 'SPU-MEM-IP15/%%'
              AND o.created_at >= %s""",
            (tenant_id, anomaly_since),
        ).fetchone()
        return {
            "sku_count": len(skus),
            "order_count": order_count,
            "gmv_minor": gmv,
            "after_sales_count": after_sales_count,
            "refunded": anomaly["refunded"],
            "total": anomaly["total"],
        }
