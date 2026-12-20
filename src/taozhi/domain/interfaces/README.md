# 领域端口与注册表 (`domain/interfaces`)

定义 `domain` 与 `application` 对 `infrastructure` 的抽象端口协议及组合根注入注册表。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识应用端口稳定契约包 |
| `agent_runtime.py` | 定义智能体运行核端口（`AgentRuntime`、`AgentHarnessPort`、`ToolLedgerPort`、`AgentWorkspacePort`、`AgentSessionPort`）及调研可插拔策略协议（`ResearchContextCompressor`、`EvidenceProjector`、`ReportSynthesizer`、`ResearchStrategies`） |
| `common.py` | 定义通用端口：`IdGenerator`（编号生成）与 `TraceSink`（诊断审计接收器） |
| `documents.py` | 定义文档解析、切片、存储、向量编码、词法索引与仓储端口及异常类型 |
| `mcp.py` | 定义 `MCPClient` 协议及 MCP 客户端全局配置与读取注册表（`configure_mcp_client`、`get_mcp_client`） |
| `memory.py` | 定义记忆大类统一对外门面 `MemorySystem`、底层存储接口 `MemoryStore`/`ConversationMemory` 及全局注册读写 |
| `model.py` | 定义模型网关端口 `ModelGateway` 及 `ModelError`、`ModelUnavailable` 异常 |
| `model_runtime.py` | 定义分层模型调用端口 `ModelRuntime`、`ModelClient`、`ModelEndpoint` 与 `ModelTier` 等级契约 |
| `ports.py` | 管理 `services`、`document`、`bi`、`evaluation` 与 `research` 五类数据仓储端口注册表 |
| `rag.py` | 定义 RAG 数据/执行端口（`RagDataStore`、`RagExecutionStore`、`TaskExecutionStore`）、可插拔策略协议（`EvidenceCompressor`、`AnswerVerifier`、`CitationCompactor`、`RerankStrategy`、`PackedEvidence`）及 `HydeSettings` |
