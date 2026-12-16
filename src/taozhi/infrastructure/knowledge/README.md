# 知识检索与存储 (`infrastructure/knowledge`)

提供企业文档解析渲染、向量编码与缓存、Elasticsearch 词法索引、授权前置混合检索、语义缓存及附件对象存储。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识知识基础设施包 |
| `chunker.py` | 基于 `tiktoken` 与 `langchain-text-splitters` 实现 `StructureAwareChunker` 与精确 Token 计数 |
| `docx_html.py` | 将 DOCX 原件安全渲染为带转义的 HTML 片段（`render_docx_html`） |
| `embedding.py` | 本地向量服务 HTTP 客户端，支持切片编码、查询编码、重排与不可用时词法降级 |
| `es_index.py` | Elasticsearch 索引管理、中文分词配置及权限前置 BM25 切片召回 |
| `import_adapters.py` | 将解析、嵌入、ES、存储与 ID 生成封装为文档导入端口适配器 |
| `index_cache.py` | 按切片指纹缓存并复用向量结果（`encode_index`） |
| `ingest.py` | 上传文件格式校验、PDF/DOCX 文本抽取（含可选 OCR）与结构感知切片 |
| `retriever.py` | 授权候选集内的不可变混合检索（BM25 + 字符向量 + 语义向量 + HyDE），支持 ANN 距离闸门精确短语/高顺位词法豁免与精排精确短语微调，按子查询独立匹配书名号并在多问句时保留跨文档范围 |
| `semantic_cache.py` | 实现校验租户、密级、主体与脱敏范围的多租户语义答复缓存 `SemanticCache` |
| `storage.py` | 提供 `MinioBlobStore`、`LocalBlobStore` 与双写/回退 `DualBlobStore` 对象存储层 |

> 算法迭代约定：每次修改本目录检索召回、切分或重排算法，必须在对应体系发布目录（[RAG](../../../../docs/release/rag/README.md) / [Agent](../../../../docs/release/agents/README.md)）按模板新增一篇独立版本文档，不得覆盖旧版本记录。
