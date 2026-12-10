# MCP 协议与客户端 (`infrastructure/mcp`)

实现 Anthropic Model Context Protocol (MCP) 协议契约、参数 Schema 校验、内置电商调研工具服务端及远端检索客户端。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 导出 MCP 服务端、客户端适配器与协议模型 |
| `adapter.py` | 实现 `McpClientAdapter`，将 MCP 工具发现与调用桥接到应用层 `MCPClient` 契约 |
| `protocol.py` | 定义 MCP 核心协议模型：`McpToolDefinition`、`McpContentItem`、`McpCallToolResult` |
| `remote_search.py` | 通过 Streamable HTTP 调用远端 MCP 服务执行 `web_search` 与 `web_fetch` |
| `runtime.py` | 在组合根中构造并注入默认 MCP 客户端（`configure_default_mcp_client`） |
| `schema.py` | 按 JSON Schema 为 MCP 工具调用补齐默认值并执行递归参数校验 |
| `server.py` | 实现 `EcommerceMcpServer`，向调研智能体暴露 1688、Amazon、全网搜索、网页抓取等工具 |
