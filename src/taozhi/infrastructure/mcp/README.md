# MCP 协议与客户端 (`infrastructure/mcp`)

实现符合 TDQS v1.3 标准的 Model Context Protocol (MCP) 协议契约、14 项单一声明式工具注册表、四维行为语义注解（Annotations）、参数校验、内置电商调研工具服务端及远端检索客户端。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 导出 MCP 服务端、客户端适配器与协议模型 |
| `adapter.py` | 实现 `McpClientAdapter`，按应用登记的只读/幂等键策略注入稳定业务幂等键与受控重试，并提供单飞去重缓存、边界净化与追踪属性 |
| `protocol.py` | 定义 MCP 核心协议模型：`McpToolAnnotations`、`McpToolDefinition`、`McpContentItem`、`McpCallToolResult` |
| `registry.py` | 单一声明式工具注册表 `BUILTIN_TOOLS`（14 项），统一定义消歧描述、跨字段校验 Schema、闭合输出契约、四维注解及显式按需开启的 `max_retries`（默认 `0`）/`idempotency_key_param` |
| `remote_search.py` | 通过会话复用的 Streamable HTTP 调用远端 MCP 服务执行 `web_search` 与 `web_fetch`（已清理无调用会话重置函数） |
| `runtime.py` | 在组合根中构造并注入默认 MCP 客户端（`configure_default_mcp_client`） |
| `schema.py` | 按 JSON Schema 为 MCP 工具调用补齐默认值并执行参数校验 |
| `server.py` | 实现 `EcommerceMcpServer`，向调研智能体暴露全量内置工具与注解并返回结构化错误信封 |
