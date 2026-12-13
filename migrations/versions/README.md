# migrations/versions/

Alembic 数据库迁移脚本目录，所有已发布迁移文件只追加、不修改。

| 文件 | Revision | 职责 |
| --- | --- | --- |
| `001_baseline.py` | `001_baseline` | 执行 `../sql/001_baseline.sql` 建立初始全量表结构、索引与约束 |
| `002_eval_idempotency_and_visual_model.py` | `002_eval_idempotency_and_visual_model` | 扩展 `alembic_version.version_num`；为 `eval_datasets` 增加 `source_corpus_sha256` 与 `status`（`draft`/`frozen`/`archived`）；建立独立用例表 `eval_dataset_cases`；补充快照与逐例结果分面及 `error_kind`/`metric_scores`；为 `eval_runs` 增加 `metric_schema_version` 并扩展审计动作枚举 |
| `003_drop_eval_legacy_compat_columns.py` | `003_drop_eval_legacy_compat_columns` | 完成存量数据与状态回填至 `eval_dataset_cases` 及 `eval_datasets.status` 后，移除 `eval_datasets` 表上的历史兼容列 |
| `004_drop_legacy_runtime_artifacts.py` | `004_drop_legacy_runtime_artifacts` | 删除 `legacy_archive` 表，并收紧 `jobs_state_check`、`eval_audit_logs_action_check` 及评测 `mode`/`source` 约束（仅保留 `live`） |
| `005_production_rag_and_memory.py` | `005_production_rag_and_memory` | 为 `documents` 增加 `published_version`，新增 `es_sync_outbox`、`semantic_cache_entries`、`long_term_memory_facts` 与 `long_term_memory_rules` |
| `006_bi_job_kind.py` | `006_bi_job_kind` | 扩展 `jobs.kind` 支持 `bi`，更新指标来源校验与轨迹中心部分索引 |
| `007_enterprise_knowledge_governance.py` | `007_enterprise_knowledge_governance` | 扩展文档时效与渠道分类元数据，并创建问答反馈与知识缺口治理表 |
| `008_semantic_cache_production_indexes.py` | `008_semantic_cache_production_indexes` | 为 `semantic_cache_entries` 增加 `tenant_epoch`/`hits` 列及 pgvector HNSW、GIN(doc_ids) 与纪元索引，支撑多副本 Worker 共享语义缓存 |
