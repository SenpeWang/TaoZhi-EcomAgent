# RAG 端口桥接 (`infrastructure/rag`)

将持久化仓储、向量检索与模型网关封装为 `application/rag` 所需的领域端口适配器。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 RAG 运行时适配器包 |
| `adapters.py` | 实现 `RagExecutionStoreAdapter`、`RagDataStoreAdapter`、`JobTaskExecutionStore` 等适配器，并在 `build_rag_ports` 中统一装配压缩/核验/引用重排默认策略 |
