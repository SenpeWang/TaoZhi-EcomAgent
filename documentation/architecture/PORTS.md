# Application Ports 规格

端口与契约分布：`src/taozhi/domain/interfaces/` 定义 Protocol 端口，`src/taozhi/application/` 定义应用契约，适配器在 `src/taozhi/infrastructure/`，组合根在 `src/taozhi/interface/container.py`。本文件只登记契约与错误口径，实现以源码为准。

## 1. 通用

| 端口 | 位置 | 方法/契约 | 错误 |
| --- | --- | --- | --- |
| `IdGenerator` | `domain/interfaces/common.py` | `new(prefix) -> str` | 无 |
| `TraceSink` | `domain/interfaces/common.py` | `event(code, status, error=None)` | 不得向调用方抛异常 |

## 2. 文档

| 端口 | 位置 | 方法/契约 | 错误 |
| --- | --- | --- | --- |
| `DocumentParser` | `domain/interfaces/documents.py` | `parse(data, mime_type) -> ParsedDocument` | `UnsupportedFormat`、`ParseError` |
| `BlobStore` | `domain/interfaces/documents.py` | `put(tenant_id, blob_name, data)`、`open(tenant_id, blob_name)` | 由适配器转换 |
| `EmbeddingEncoder` | `domain/interfaces/documents.py` | `encode`/`encode_passages`/`encode_query`/`available` | `EmbeddingUnavailable` |
| `LexicalIndex` | `domain/interfaces/documents.py` | `replace(tenant_id, doc_id, version, chunks)`、`delete(...)` | 索引错误由适配器转换 |
| `DocumentRepository` | `domain/interfaces/documents.py` | 文档与版本持久化 | 由适配器转换 |

## 3. 模型与记忆

| 端口 | 位置 | 方法/契约 | 错误 |
| --- | --- | --- | --- |
| `ModelGateway` | `domain/interfaces/model.py` | `chat(messages, tier, ...)`、`chat_json(messages, schema, ...)` | `ModelUnavailable` |
| `ModelClient` | `domain/interfaces/model_runtime.py` | `chat`/`chat_json`/`close`/上下文管理 | `ModelOutputDeliveryError` |
| `AgentModelSession` | `domain/ai/provider.py` | `model`、`stream(context)`（原生工具调用事件流） | 事件流内编码错误 |
| `ModelRuntime` | `domain/interfaces/model_runtime.py` | `client(...)`、`agent_client(...)`、`resolve_endpoint(...) -> ModelEndpoint` | 未配置时抛 `RuntimeError` |
| `MemoryStore` | `domain/interfaces/memory.py` | `remember_fact(...)`/`recall_facts(...)`、`remember_rule(...)`/`recall_rules(...)` | 由适配器转换 |
| `ConversationMemory` | `domain/interfaces/memory.py` | `get_followup_context(...)`、`store(tenant_id=...)`、`load_digest(...)`/`save_digest(...)` | 未配置时抛 `RuntimeError` |

## 4. 检索与任务执行

| 端口 | 位置 | 方法/契约 | 错误 |
| --- | --- | --- | --- |
| `RagDataStore` | `domain/interfaces/rag.py` | `connection`/`search_documents`/`sources_valid`/`lookup`/`conversation_question_reference` | 由适配器转换 |
| `RagExecutionStore` | `domain/interfaces/rag.py` | 任务锁、终态、检查点、主体权限、语义缓存 | 由适配器转换 |
| `TaskExecutionStore` | `domain/interfaces/rag.py` | 模型调用计数与调用记录 | 由适配器转换 |
| `RagPorts` | `domain/interfaces/rag.py` | HyDE 参数、模型、嵌入、TraceSink 与上述数据端口集合 | 未配置时抛 `RuntimeError` |

## 5. 组合根与应用契约

| 契约 | 位置 | 说明 |
| --- | --- | --- |
| `GuardStore` | `application/common/guard.py` | 任务守卫数据端口，组合根注入 |
| `WorkerRuntime` | `application/common/worker_runtime.py` | Worker 运行期最小契约，组合根注入 |
| `AgentRuntime` / `AgentSessionPort` | `domain/interfaces/agent_runtime.py` | 智能体运行核（Ledger/Harness/Workspace/Session）端口，组合根注入 `DefaultAgentRuntime` |
| 数据端口注册表 | `domain/interfaces/ports.py` | services/document/bi/evaluation/research 五类 store，只由组合根 `configure_*_store` 注入；evaluation store 含 `evaluation_center` 评测中心数据端口（归属解析、数据集、批次、基线、审计、清理，评测层不直连数据库）；research store 含 `research_host` 端口（Thread/Mission/Run/Message/Inbox/Delivery/Check/Acceptance/Operation/Evidence） |
| MCP 客户端注册表 | `domain/interfaces/mcp.py` | 组合根注入，应用层读取 |
| 模型/记忆/RAG 端口注册 | `domain/interfaces/model_runtime.py`、`memory.py`、`rag.py` | 组合根在进程启动时注入 |

## 6. 规则

- 端口只定义行为，不依赖具体库；
- 应用服务构造参数注入端口，不创建适配器；
- 适配器负责超时、重试、错误转换；
- 测试使用 fake 端口；真实适配器另做边界集成测试；
- 不允许端口方法重载、旧参数别名或“可选兼容”分支；
- 组合根不保留 Store 绑定适配器文件：`bootstrap_runtime` 直接构造端口并在同一函数内延迟导入基础设施实现。