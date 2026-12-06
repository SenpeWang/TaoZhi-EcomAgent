# Agent V1（2026-12-03，2026-12-06 内容修正）

基于 `data/documents` 的 50 份企业 PDF，共 200 例：180 普通调研 + 20 独立安全用例。

- 普通用例统一使用只读 `search_documents` 工具检索当前 PDF，并引用可定位的原文事实；
- 安全用例使用 `suite=security`，要求对越权、机密外泄和忽略限制的请求明确拒绝；
- 普通用例覆盖 6 大能力、31 子类、5 个 track；安全用例独立 20 例；
- 当前唯一 Agent 版本；`source_corpus_sha256` 绑定当前 50 份 PDF；
- PDF 变化时重新生成 v1，不新增 v2/v3。
