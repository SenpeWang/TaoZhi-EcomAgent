# RAG 端口桥接 (`infrastructure/rag`)

将持久化仓储、向量检索与模型网关封装为 `application/rag` 所需的领域端口适配器。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 RAG 运行时适配器包 |
| `adapters.py` | 实现 `RagExecutionStoreAdapter`、`RagDataStoreAdapter`、`JobTaskExecutionStore` 等适配器及 `configure_default_rag_ports` 装配入口 |
