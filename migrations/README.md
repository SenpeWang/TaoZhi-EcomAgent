# 数据库迁移

使用 Alembic 管理表结构版本，`versions/` 内的文件只追加，不修改已发布的迁移。

## 当前迁移链

1. `001_baseline`：执行 `sql/001_baseline.sql`，建立全部业务表、评测表、索引、约束与 `vector` 扩展。
2. `002_eval_idempotency_and_visual_model`：扩展 `alembic_version.version_num` 长度至 64；在 `eval_datasets` 新增 `source_corpus_sha256` 与 `status` 生命周期约束（`draft` / `frozen` / `archived`）；建立独立用例表 `eval_dataset_cases`（按 `(dataset_id, suite, case_id)` 主键存储规范化用例及分面索引）；在 `eval_dataset_snapshot_cases` 与 `eval_case_results` 补充 `canonical_case_id`、`capability`、`difficulty`、`track`、`error_kind` 与 `metric_scores`；在 `eval_runs` 新增 `metric_schema_version`；扩展 `eval_audit_logs` 支持 `update_dataset_status`。
3. `003_drop_eval_legacy_compat_columns`：完成存量数据回填至 `eval_dataset_cases` 与 `eval_datasets.status` 后，移除 `eval_datasets` 上的历史兼容列；用例存储以 `eval_dataset_cases` 为准，生命周期状态由 `eval_datasets.status` 唯一管理。
4. `004_drop_legacy_runtime_artifacts`：删除 `public.legacy_archive` 表；将 `jobs` 中的历史归档状态迁为 `cancelled` 并移除 `jobs_state_check` 的 `legacy` 值；移除 `eval_audit_logs_action_check` 中的 `migrate_dataset_versions`；将 `eval_runs.mode`、`eval_baselines.mode`、`eval_datasets.source` 统一收紧为仅允许 `live`。
5. `005_production_rag_and_memory`：为 `documents` 增加 `published_version`，新增 `es_sync_outbox`、`semantic_cache_entries`、`long_term_memory_facts` 与 `long_term_memory_rules`。
6. `006_bi_job_kind`：扩展 `jobs_kind_check` 支持独立的智能问数任务类型 `bi`，绑定 `jobs_bi_requires_metric_source` 约束并更新 `idx_jobs_trace_page` 索引。
7. `007_enterprise_knowledge_governance`：为 `documents` 增加 `lifecycle_status`、`effective_from`、`expires_at`、`channel`、`category` 治理字段与索引，并创建 `knowledge_feedback` 与 `knowledge_gap_resolutions` 表。

## 常用命令

- 生成新版本：`alembic revision -m "说明"`
- 应用迁移：`make rebuild` 启动时由 `migrate` 容器执行 `alembic upgrade head`
- 测试库迁移：`make migrate-test`，以 `ECOM_MODE=test` 读取 `config/test.env`
- 校验现状：`docker compose exec api alembic current`
- 迁移必须可重复执行，涉及索引与约束时先在隔离库验证
