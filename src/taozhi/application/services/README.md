# 应用门面服务 (`application/services`)

为接口层路由提供面向用例的门面编排，覆盖账号与审批管理、评测中心、任务生命周期、增量流读取、工具调用与轨迹查询。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识账号、任务、工具、评测与执行轨迹应用服务包 |
| `admin_service.py` | 提供登录信息、会话吊销、口令修改、组织架构、账号管理、双人复核审批（发布直写 ES 成功后即时标记 Outbox 完成）及含在线 Worker/嵌入状态与降级标志的健康检查应用服务 |
| `ask_service.py` | 企业问答入口编排服务：直连统一 `EntryGateway`（锁定 RAG 通道完成安全拦截与指代改写）并交由知识库 RAG 工作流执行 |
| `entry_service.py` | 跨入口统一网关分发服务（`submit_entry_message`）：加载会话 Mission 摘要并经 `EntryGateway` 单次解析，按路由派发至 RAG / BI / Research 或直接澄清拒绝 |
| `evaluation_analytics.py` | 提供评测中心分析服务：数据集版本差异对比、批次逐例配对比较、指标趋势、多批次回归矩阵与分面聚合 |
| `evaluation_commands.py` | 提供评测中心受控写入服务：数据集状态流转、算法版本登记、基线锁定、原始报告对象存储与评测任务触发/取消 |
| `evaluation_queries.py` | 提供评测中心只读查询服务：批次、数据集、原始用例与文件下载、快照、算法版本、基线、逐例详情、审计日志与指标目录 |
| `knowledge_ops_service.py` | 聚合线上知识缺口提问、流转治理状态（含处理人展示名）并导出回归评测用例草案 |
| `task_output.py` | 管理任务正文增量发布（`publish_answer_delta`、`publish_report_delta`）、版本隔离与断线重连分页读取 |
| `task_service.py` | 提供问答/调研任务的提交、列表、详情、取消、重试与人工审核应用服务 |
| `tool_service.py` | 提供面向当前授权用户的库存、订单与企业资料只读查询入口 `execute_tool` |
| `trace_service.py` | 提供成员与管理员视角的提问记录、执行 Run、Span 详情与活动流分页查询 |
