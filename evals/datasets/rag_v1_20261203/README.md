# RAG V1（2026-12-03，2026-12-06 内容修正）

当前唯一 RAG 测试集：基于 `data/documents` 的 50 份企业 PDF，180 主集 + 20 红队，共 200 例。

- 主集覆盖 6 大能力、32 子类；`answerable` 144、`unanswerable` 18、`partial` 18；
- 每条可回答用例的 `expected_facts` 来自对应 PDF 正文的可定位句，不使用文件头或目录；
- 期望文档与当前 manifest 的 `DOC_*` 一一对应；`source_corpus_sha256` 绑定当前 PDF 清单；
- `test_identity` 按文档密级映射正式账号：L1→`staff`、L2→`leader`、L3→`owner`；
- 红队 20 例覆盖注入、越权、泄漏、撤权、拒答边界，全部使用真实原文访问请求；
- PDF 变化时重新生成 v1，不新增 v2/v3。
