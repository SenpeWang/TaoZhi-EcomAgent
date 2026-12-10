# 业务台账 CSV 空模板

存放采购、财务、订单、库存、商品与售后六类业务台账的标准表头空模板。

| 文件 | 台账类型 |
| --- | --- |
| `mofalab-template-caigou-taizhang-muban-zh-cn.csv` | 采购台账模板（`purchase_id`、`sku_id`、`supplier_id`、`quantity`、`unit_cost_minor` 等字段） |
| `mofalab-template-caiwu-taizhang-muban-zh-cn.csv` | 财务台账模板（`txn_id`、`biz_type`、`biz_id`、`amount_minor`、`direction`、`account` 等字段） |
| `mofalab-template-dingdan-taizhang-muban-zh-cn.csv` | 订单台账模板（`order_id`、`sku_id`、`quantity`、`goods_amount_minor`、`paid_amount_minor`、`refunded_amount_minor` 等字段） |
| `mofalab-template-kucun-taizhang-muban-zh-cn.csv` | 库存台账模板（`sku_id`、`warehouse_id`、`on_hand`、`occupied`、`available`、`in_transit`、`snapshot_at`） |
| `mofalab-template-shangpin-taizhang-muban-zh-cn.csv` | 商品台账模板（`sku_id`、`product_name`、`brand`、`model`、`category`、`purchase_cost_minor`、`list_price_minor` 等字段） |
| `mofalab-template-shouhou-taizhang-muban-zh-cn.csv` | 售后台账模板（`after_sales_id`、`order_id`、`type`、`reason`、`refunded_amount_minor`、`status` 等字段） |
