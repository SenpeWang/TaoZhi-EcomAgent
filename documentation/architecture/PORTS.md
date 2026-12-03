# Application Ports 规格

端口定义在 `src/taozhi/application/ports/`，全部使用 `typing.Protocol`。适配器在 `src/taozhi/infrastructure/`，组合根在 `src/taozhi/server/container.py`。

## 1. 通用

| 端口 | 方法/契约 | 错误 |
| --- | --- | --- |
| `Clock` | `now() -> datetime` | 无 |
| `IdGenerator` | `new(prefix: str) -> str` | 无 |
| `UnitOfWork` | `transaction()` 上下文 | `PersistenceError` |
| `TraceSink` | `event(code, status, error=None)` | 不向上抛异常 |
| `AuditSink` | `record(actor, action, target, detail)` | `AuditError` |

## 2. 文档

| 端口 | 方法 | 错误 |
| --- | --- | --- |
| `DocumentParser` | `parse(data, mime) -> ParsedDocument` | `UnsupportedFormat`、`ParseError` |
| `DocumentRepository` | `get/list/create/update/delete` | `NotFound`、`Conflict` |
| `DocumentVersionRepository` | `current(version)`、`save` | `NotFound` |
| `ChunkRepository` | `replace(version, chunks)`、`search` | `PersistenceError` |
| `BlobStore` | `put/open/delete` | `StorageUnavailable` |
| `EmbeddingEncoder` | `encode(texts) -> list[Vector]` | `EmbeddingUnavailable` |
| `LexicalIndex` | `index/delete/search` | `IndexUnavailable` |

## 3. 检索与模型

| 端口 | 方法 | 错误 |
| --- | --- | --- |
| `KnowledgeRetriever` | `search(principal, query, limit) -> Evidence[]` | `RetrievalError` |
| `ModelGateway` | `chat(messages, tier, max_tokens)`、`chat_json` | `ModelUnavailable`、`ModelTimeout` |
| `UsageRecorder` | `remaining(job_id)`、`record(call)` | `BudgetExceeded` |

## 4. 搜索

| 端口 | 方法 | 错误 |
| --- | --- | --- |
| `WebSearchProvider` | `search(query, limit, deadline)` | `SearchUnavailable`、`SearchTimeout` |
| `WebFetchProvider` | `fetch(url, deadline)` | `FetchUnavailable` |
| `CompositeSearch` | 顺序调用 providers，共享总 deadline | 保留各 provider 错误分类 |

## 5. 评测

| 端口 | 方法 | 错误 |
| --- | --- | --- |
| `DatasetRegistry` | `register/load/resolve` | `DatasetNotFound` |
| `EvaluationRepository` | `save_run/save_cases/query` | `PersistenceError` |
| `BaselineService` | `activate(run_id)` | `BaselineConflict` |
| `ReportPublisher` | `publish(report) -> RunId` | `ReportInvalid` |

## 6. 规则

- 端口只定义行为，不依赖具体库；
- 应用服务构造参数注入端口，不创建适配器；
- 适配器负责超时、重试、错误转换；
- 测试使用 fake 端口；真实适配器另做边界集成测试；
- 不允许端口方法重载、旧参数别名或“可选兼容”分支。