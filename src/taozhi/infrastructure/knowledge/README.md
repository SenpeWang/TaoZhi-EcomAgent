# 知识检索与存储 (`infrastructure/knowledge`)

提供企业文档解析渲染、向量编码与缓存、Elasticsearch 词法索引、授权前置混合检索、语义缓存及附件对象存储。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识知识基础设施包 |
| `chunker.py` | 基于 `tiktoken` 与 `langchain-text-splitters` 实现 `StructureAwareChunker` 与精确 Token 计数 |
| `docx_html.py` | 将 DOCX 原件安全渲染为带转义的 HTML 片段（`render_docx_html`） |
| `embedding.py` | 本地向量服务 HTTP 客户端，支持切片编码、查询编码、重排与不可用时词法降级 |
| `es_index.py` | Elasticsearch 索引管理、中文分词配置及权限前置 BM25（编码及未点名文档图表词组加权）切片召回 |
| `import_adapters.py` | 将解析、嵌入、ES、存储与 ID 生成封装为文档导入端口适配器 |
| `index_cache.py` | 按切片指纹缓存并复用向量结果（`encode_index`） |
| `ingest.py` | 上传文件格式校验、MinerU GPU 版面/表格解析客户端、DOCX/MD 抽取与结构感知切片 |
| `retriever.py` | 授权候选集内的不可变混合检索（BM25 + 字符向量 + 语义向量 + HyDE + 编码全局/图表点名限定补查；ES/pgvector 均空时自动回落本地全量并保留精确编码提权），提供可插拔 `BgeRerankStrategy` 精排策略，支持同页相邻小节上下文拼合、ANN 距离闸门豁免、点名文档精排提权与分档配额（单点名 8 / 多点名 5 切片），按子查询继承并独立匹配书名号 |
| `semantic_cache.py` | 实现校验租户、密级、主体与脱敏范围的多租户语义答复缓存 `SemanticCache` |
| `storage.py` | 提供 `MinioBlobStore`（支持 `ECOM_MINIO_PUBLIC_ENDPOINT` 公开域名离线预签名）与本地回退 `LocalBlobStore` 对象存储层 |

> 算法迭代约定：每次修改本目录检索召回、切分或重排算法，必须在对应体系发布目录（[RAG](../../../../docs/release/rag/README.md) / [Agent](../../../../docs/release/agents/README.md)）按模板新增一篇独立版本文档，不得覆盖旧版本记录。
