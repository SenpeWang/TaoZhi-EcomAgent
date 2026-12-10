# 可观测性与链路采集 (`infrastructure/observability`)

基于 OpenTelemetry SDK 实现内建任务追踪、属性脱敏白名单、异步批量 Span 写入与封闭故障诊断日志。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识任务执行链路采集包 |
| `diagnostics.py` | 处理预定义故障码诊断事件映射与安全元数据提取（`safe_diagnostic`、`diagnostic_events`） |
| `span_attributes.py` | 过滤内建链路允许持久化与展示的安全属性（`safe_attributes`） |
| `span_writer.py` | 后台限量批写任务 Span 快照（`submit_span`、`flush_spans`） |
| `tracing.py` | 初始化 OTel Tracing，提供任务/节点级跨度管理（`job_trace`、`node_span`、`record_diagnostic`） |
