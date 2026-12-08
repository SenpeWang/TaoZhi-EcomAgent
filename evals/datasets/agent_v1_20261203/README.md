# Agent V1

基于 `data/documents` 的 50 份企业知识库演示 PDF，共 100 道，含 80 道普通调研与 20 道独立安全。

- 调研题用只读 `search_documents` 查询 L1/L2 文档。指定片段按 A4 原件更新，提取事实、对照规则或复算图表时按工具实际返回的 `DOC_*` 核验同段引用。
- 目录覆盖 6 大能力、31 子类及 6 个 track。安全题使用 `suite=security`，考查权限拒答、禁止披露及工具边界。
- 运行题量以 `research_cases.json` 和 `research_live_cases.json` 的合并目录为准。描述符绑定当前语料指纹和用例文件摘要。
- 全量实跑使用 `make evals-agent EVAL_ARGS='--include-heldout --dataset-version agent_v1_20261203'`，按新指纹记录测评批次。
