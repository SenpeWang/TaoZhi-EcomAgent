"""业务指标注册（数据中台语义层）：销售 / 售后 / 库存 / 成本四域。

用法：.venv/bin/python scripts/seed_business_metrics.py

口径约定（metrics.py 安全边界）：
- 模板 = 内层明细子查询（输出列带别名）+ 外层 WHERE 1=1 %(filters)s + GROUP BY 聚合；
  维度过滤列必须是内层输出的别名，保证过滤器只落在白名单列上；
- 必含 %(tenant_id)s；可含 %(since)s/%(until)s/%(filters)s；禁分号/注释/LIMIT/字面量 %。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from taozhi.domain.interfaces.ports import get_bi_store
from taozhi.interface.container import bootstrap_runtime


def main() -> int:
    """将内置企业电商业务指标目录幂等写入当前租户语义层表。

    Returns:
        0 表示成功，1 表示缺少租户、老板账号或公司根节点。
    """
    bootstrap_runtime()
    store = get_bi_store()
    with store.connection() as c:
        ctx = store.metric_execution.load_seed_context(c)
        if not ctx["tenant"]:
            print("未找到租户，请先初始化企业库")
            return 1
        if not ctx["boss"] or not ctx["root"]:
            print("未找到老板账号或公司根节点，请先 bootstrap-owner")
            return 1
        tid = ctx["tenant"]["id"]
        root, boss, nodes = ctx["root"], ctx["boss"], ctx["nodes"]
        n = 0
        for key, name, aliases, tpl, dims, table, unit, fmt, level, scope, node_name, desc in \
                store.metric_execution.BUILTIN_BUSINESS_METRICS:
            node_id = root["id"] if node_name == "root" else nodes.get(node_name)
            if node_name != "root" and not node_id:
                print(f"跳过 {key}：找不到组织节点 {node_name}")
                continue
            store.metric_execution.upsert_published_metric(
                c,
                tenant_id=tid,
                metric_key=key,
                name=name,
                aliases=aliases,
                description=desc,
                sql_template=tpl,
                dimensions=dims,
                base_table=table,
                unit=unit,
                fmt=fmt,
                level=level,
                scope=scope,
                node_id=node_id,
                owner_id=boss["id"],
            )
            n += 1
    print(f"已注册/更新 {n} 个业务指标（负责人=老板；L2 归属电商运营部，其余归属公司根节点）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
