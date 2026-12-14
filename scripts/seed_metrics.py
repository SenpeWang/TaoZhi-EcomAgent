"""种子指标：淘智运营指标与电商业务指标（销售 / 售后 / 库存 / 成本，零造假数据）。

用法：.venv/bin/python scripts/seed_metrics.py [--scope ops|business|all]

指标口径模板约定（metrics.py 安全边界）：
- 必须含 %(tenant_id)s；可含 %(since)s/%(until)s/%(filters)s；禁止自带 LIMIT/分号/注释；
- 字面量 % 必须写成 %%；维度列必须在 dimensions 白名单内；
- 业务指标模板 = 内层明细子查询（输出列带别名）+ 外层 WHERE 1=1 %(filters)s + GROUP BY 聚合。
"""

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from taozhi.domain.interfaces.ports import get_bi_store
from taozhi.interface.container import bootstrap_runtime

METRICS = [
    (
        "ops.docs_published_total",
        "已发布文档总数",
        ["文档总数", "发布文档数", "资料库总量", "有多少文档", "知识库规模"],
        "SELECT count(*) AS value FROM documents WHERE tenant_id=%(tenant_id)s AND state='published'",
        [],
        "documents",
        "篇",
        "number",
        1,
        "company",
        "知识库中已发布（员工可检索）的文档总量。",
    ),
    (
        "ops.docs_pending_review",
        "待审批文档数",
        ["待审批", "待审核文档", "等审批的资料", "卡在审核"],
        "SELECT count(*) AS value FROM documents WHERE tenant_id=%(tenant_id)s AND state='review'",
        [],
        "documents",
        "篇",
        "number",
        1,
        "company",
        "已提交发布审批、尚未走完流程的文档数。",
    ),
    (
        "ops.docs_by_level",
        "各密级文档分布",
        ["密级分布", "文档密级", "机密等级分布", "几级机密"],
        "SELECT level, count(*) AS value FROM documents WHERE tenant_id=%(tenant_id)s AND state='published' GROUP BY level ORDER BY level",
        ["level"],
        "documents",
        "篇",
        "number",
        1,
        "company",
        "按密级（1 全员 / 2 部门 / 3 老板）统计已发布文档数。",
    ),
    (
        "ops.questions_total",
        "提问任务量",
        ["提问量", "问答次数", "问题数", "问了多少", "咨询量"],
        "SELECT count(*) AS value FROM jobs WHERE tenant_id=%(tenant_id)s AND kind='ask' AND created_at >= %(since)s",
        [],
        "jobs",
        "次",
        "number",
        2,
        "org",
        "统计周期内员工提交的问答任务数。",
    ),
    (
        "ops.questions_insufficient_rate",
        "资料不足率",
        ["答不上来的比例", "无资料率", "未命中率", "资料不足占比"],
        "SELECT round(100.0 * count(*) FILTER (WHERE (result->>'hard_block')::boolean) / NULLIF(count(*),0), 2) AS value FROM jobs WHERE tenant_id=%(tenant_id)s AND kind='ask' AND created_at >= %(since)s",
        [],
        "jobs",
        "%",
        "percent",
        2,
        "org",
        "检索授权资料不足、未给出事实结论的任务占比——知识库缺口的核心信号。",
    ),
    (
        "ops.jobs_by_state",
        "任务状态分布",
        ["任务分布", "进行中的任务", "任务状态", "排队任务"],
        "SELECT state, count(*) AS value FROM jobs WHERE tenant_id=%(tenant_id)s AND created_at >= %(since)s GROUP BY state ORDER BY value DESC",
        ["state"],
        "jobs",
        "个",
        "number",
        1,
        "company",
        "按任务状态统计周期内任务数（queued/running/completed/review 等）。",
    ),
    (
        "ops.approvals_pending",
        "待审批量",
        ["待我审批", "审批积压", "等我审的", "审批队列"],
        "SELECT required_role, count(*) AS value FROM approvals WHERE tenant_id=%(tenant_id)s AND state='pending' AND created_at >= %(since)s GROUP BY required_role",
        ["required_role"],
        "approvals",
        "个",
        "number",
        2,
        "org",
        "待处理审批按所需角色分布。",
    ),
    (
        "sys.audit_events_total",
        "审计事件量",
        ["审计日志量", "操作记录数", "谁在操作系统"],
        "SELECT count(*) AS value FROM audit_events WHERE tenant_id=%(tenant_id)s AND created_at >= %(since)s",
        [],
        "audit_events",
        "条",
        "number",
        3,
        "company",
        "统计周期内审计事件数（三级机密，仅老板可见）。",
    ),
    (
        "sys.model_calls_by_role",
        "模型调用分布",
        ["模型调用", "智能体调用量", "token 消耗分布", "专家调用统计"],
        "SELECT role, count(*) AS value FROM model_calls WHERE tenant_id=%(tenant_id)s GROUP BY role ORDER BY value DESC",
        ["role"],
        "model_calls",
        "次",
        "number",
        3,
        "company",
        "按智能体角色统计模型调用次数（三级机密，仅老板可见）。",
    ),
]


def _seed_ops(store: Any, conn: Any, ctx: dict) -> int:
    """将内置运营指标写入语义层并返回写入数量。"""
    for key, name, aliases, tpl, dims, table, unit, fmt, level, scope, desc in METRICS:
        store.metric_execution.upsert_published_metric(
            conn,
            tenant_id=ctx["tenant"]["id"],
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
            node_id=ctx["root"]["id"],
            owner_id=ctx["boss"]["id"],
        )
    return len(METRICS)


def _seed_business(store: Any, conn: Any, ctx: dict) -> int:
    """将内置企业电商业务指标写入语义层并返回写入数量。"""
    tid = ctx["tenant"]["id"]
    root, boss, nodes = ctx["root"], ctx["boss"], ctx["nodes"]
    count = 0
    for (
        key,
        name,
        aliases,
        tpl,
        dims,
        table,
        unit,
        fmt,
        level,
        scope,
        node_name,
        desc,
    ) in store.metric_execution.BUILTIN_BUSINESS_METRICS:
        node_id = root["id"] if node_name == "root" else nodes.get(node_name)
        if node_name != "root" and not node_id:
            print(f"跳过 {key}：找不到组织节点 {node_name}")
            continue
        store.metric_execution.upsert_published_metric(
            conn,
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
        count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    """按口径范围注册或更新内置指标到指标语义层。

    Args:
        argv: 可选命令行参数列表。

    Returns:
        0 表示成功，1 表示缺少租户、老板账号或公司根节点。
    """
    parser = argparse.ArgumentParser(description="注册内置运营与业务指标口径")
    parser.add_argument(
        "--scope",
        choices=("ops", "business", "all"),
        default="all",
        help="写入范围：ops=运营指标，business=业务指标，all=全部（默认）",
    )
    args = parser.parse_args(argv)
    bootstrap_runtime()
    store = get_bi_store()
    with store.connection() as conn:
        ctx = store.metric_execution.load_seed_context(conn)
        if not ctx["tenant"]:
            print("未找到租户，请先初始化企业库")
            return 1
        if not ctx["boss"] or not ctx["root"]:
            print("未找到老板账号或公司根节点，请先 bootstrap-owner")
            return 1
        ops_count = _seed_ops(store, conn, ctx) if args.scope in ("ops", "all") else 0
        biz_count = _seed_business(store, conn, ctx) if args.scope in ("business", "all") else 0
    if ops_count:
        print(f"已注册/更新 {ops_count} 个运营指标（负责人=老板，归属=公司根节点）")
    if biz_count:
        print(
            f"已注册/更新 {biz_count} 个业务指标（负责人=老板；L2 归属电商运营部，其余归属公司根节点）"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
