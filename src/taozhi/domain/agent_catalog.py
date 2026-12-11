"""将业务角色编号转换为界面使用的中文名称。"""

_AGENT_NAMES = {
    "rag.planner": "查询规划器",
    "rag.generator": "知识问答生成器",
    "bi.semantic_layer": "指标语义层（受控 SQL）",
    "research.orchestrator": "调研协调员",
    "research.generalist": "综合调研员",
    "research.synthesizer": "调研报告分析师",
    "research.quick_answer": "速答专员",
    "research.market_intelligence": "市场情报分析师",
    "research.sourcing": "1688 采购分析师",
    "research.amazon_benchmark": "亚马逊竞品分析师",
    "semantic_cache": "已核验答案缓存",
}


def agent_display_name(role: str) -> str:
    """为注册的角色编号提供展示名称；未登记的角色原样返回。"""
    return _AGENT_NAMES.get(role, role)
