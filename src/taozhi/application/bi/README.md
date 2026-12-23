# 受控问数与看板 (`application/bi`)

提供基于语义层指标目录的自然语言问数（ChatBI）工作流与经营看板授权汇总查询。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识受控经营指标、问数工作流与经营看板包 |
| `dashboard.py` | 实现工作台概览（`get_dashboard_summary`）与经营指标看板（`get_bi_dashboard`）的授权查询 |
| `intent.py` | 实现 ChatBI 自然语言指标意图识别与时间范围/维度解析（`detect_data_intent`、`may_request_metric`） |
| `service.py` | 提供 ChatBI 问数提交与异步执行编排（直连统一 `EntryGateway` 锁定 BI 通道并透传改写句） |
| `state.py` | 定义 ChatBI 受控问数工作流状态契约 `BiState` |
| `workflow.py` | 组装 LangGraph 问数状态机（`bi_intent_node` 优先消费 `entry_plan.standalone_query`、`data_query_node`、`bi_publish_node`）与结果构建 |
