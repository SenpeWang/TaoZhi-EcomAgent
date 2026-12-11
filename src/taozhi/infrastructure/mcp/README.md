# MCP 协议与客户端 (`infrastructure/mcp`)

实现 Anthropic Model Context Protocol (MCP) 协议契约、单一声明式工具注册表、参数 Schema 校验、内置电商调研工具服务端及远端检索客户端。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 导出 MCP 服务端、客户端适配器与协议模型 |
| `adapter.py` | 实现 `McpClientAdapter`，联合 `domain/tool_context.py` 提供单飞去重缓存、边界净化与追踪属性 |
| `protocol.py` | 定义 MCP 核心协议模型：`McpToolDefinition`、`McpContentItem`、`McpCallToolResult` |
| `registry.py` | 单一声明式工具注册表 `BUILTIN_TOOLS`，自动派生 JSON Schema 与执行策略元数据 |
| `remote_search.py` | 通过会话复用的 Streamable HTTP 调用远端 MCP 服务执行 `web_search` 与 `web_fetch` |
| `runtime.py` | 在组合根中构造并注入默认 MCP 客户端（`configure_default_mcp_client`） |
| `schema.py` | 按 JSON Schema 为 MCP 工具调用补齐默认值并执行参数校验 |
| `server.py` | 实现 `EcommerceMcpServer`，向调研智能体暴露全量内置工具并返回结构化错误信封 |
