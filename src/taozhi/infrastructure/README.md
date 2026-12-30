# 基础设施适配层 (`infrastructure`)

实现领域端口的具体外部系统适配，包括 PostgreSQL 持久化、大模型网关、知识检索、MCP、记忆存储、可观测性与工具集。

| 目录 / 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识基础设施适配层包 |
| `business_gateway.py` | 受控实时业务系统查询客户端，负责库存/订单查询校验与敏感字段脱敏 |
| `task_queue.py` | 基于 Kafka 与数据库 Outbox 的异步任务发布中继（发消息前释放 DB 连接与行锁）及信号量背压并发消费认领循环 |
| `agent/` | 智能体运行核实现：Turn 循环、工具账本、隔离工作区、会话与 `DefaultAgentRuntime` |
| `ai/` | OpenAI 兼容大模型适配器、通道故障转移与墙钟截止控制 |
| `knowledge/` | 文档解析切片、向量/ES 混合检索、索引缓存、MinIO/本地对象存储与语义缓存 |
| `mcp/` | MCP 协议数据模型、参数 Schema 校验、内置电商工具服务端与远端 HTTP 检索客户端 |
| `memory/` | 多租户长期记忆文件仓储与会话上下文记忆适配器 |
| `observability/` | OpenTelemetry 链路采集、安全属性白名单、批写 Span 与故障诊断日志 |
| `persistence/` | PostgreSQL 连接池、LangGraph 检查点、业务与评测全套持久化仓储 |
| `rag/` | 将持久化与模型端口装配为 `application/rag` 所需适配器的桥接包 |
| `tools/` | 通道级降级执行器、SSRF 固定传输及 1688/Amazon/全网/企业文档检索等电商调研工具 |
