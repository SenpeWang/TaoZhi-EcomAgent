# evals/center/

评测中心入库编排模块，负责数据集版本登记、算法版本快照、报告校验发布、基线锁定与数据清理。

| 文件 | 用途 |
| --- | --- |
| `__init__.py` | 包初始化模块 |
| `baselines.py` | 将指定批次锁定为某数据集版本、口径与执行方式的 `active` 基线 |
| `check.py` | 评测中心完整性自检（`run_check`）：校验数据集摘要、快照一致性、基线唯一性与原始报告对象 |
| `cli.py` | 评测中心命令行入口（`python -m evals.center.cli`），提供 `register`、`publish`、`baseline`、`purge` 与 `check` 子命令 |
| `datasets.py` | 数据集描述符校验、显式 `dataset_id` 读取、原始用例装载与幂等登记（写入 `eval_datasets` 与 `eval_dataset_cases`） |
| `profiles.py` | 运行时检索、LLM 参数与 Prompt 快照提取及不可变算法版本登记 |
| `publish.py` | 报告类型识别、一致性校验、批次/逐例落库、原始报告对象入库与审计留痕（已清理无调用 `ensure_report_object`） |
| `purge.py` | 按 `runs` / `all` 口径清理评测批次或数据集登记（默认预演，加 `--yes` 执行并留审计） |
| `rag_projection.py` | RAG 三层评测报告解析、数据集版本归属、门禁校验与逐例投影（`project_rag_report`，检索层仅保留 `recall@8`/`mrr`/`ndcg@8`） |
