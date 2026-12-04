# RAG V1（2026-12-03）

当前唯一 RAG 测试集：基于 `data/documents` 的 50 份企业 PDF 生成，180 主集 + 20 红队，共 200 例。

- 身份映射：按 `expected_documents` 最高密级映射正式业务账号，L1→`staff`、L2→`leader`、L3→`owner`；
- `dataset.json.source_corpus_sha256` 绑定当前 PDF 清单指纹；PDF 变化后必须重新生成第一版，不新增 v2/v3；
- 版本名固定为 `rag_v1_20261203`，本目录是唯一有效版本。
