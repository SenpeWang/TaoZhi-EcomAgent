# evals/center/

评测中心入库编排模块，负责数据集版本登记、算法版本快照、报告校验发布、基线锁定、数据清理与历史回填。

| 文件 | 用途 |
| --- | --- |
| `__init__.py` | 包初始化模块 |
| `cli.py` | 评测中心命令行入口（`python -m evals.center.cli`），提供 `register`、`publish`、`baseline`、`migrate-versions`、`backfill`、`purge`、`backfill-snapshots` 与 `check` 子命令 |
| `datasets.py` | 数据集描述符校验、显式 `dataset_id` 读取、原始用例装载与幂等登记（写入 `eval_datasets` 与 `eval_dataset_cases`） |
| `profiles.py` | 运行时检索、LLM 参数与 Prompt 快照提取及不可变算法版本登记 |
| `publish.py` | 报告类型识别、一致性校验、批次/逐例落库（写入 `metric_schema_version`、分面维度及 `error_kind` / `metric_scores`）、原始报告对象入库与审计留痕 |
| `baselines.py` | 将指定批次锁定为某数据集版本、口径与执行方式的 `active` 基线 |
| `backfill.py` | 幂等回填历史数据集、报告对象与基线数据 |
| `purge.py` | 按 `legacy` / `runs` / `all` 口径清理归档数据集或历史批次（默认预演，加 `--yes` 执行并留审计） |
| `version_migration.py` | 将缺少 `rag_`/`agent_` 前缀的存量数据集版本与关联记录迁移至规范版本名（默认 dry-run） |
