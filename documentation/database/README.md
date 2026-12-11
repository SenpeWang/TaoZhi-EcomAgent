# 数据库模型

部署版本的表结构以 Alembic 迁移为准，当前迁移链为 `001_baseline` → `002_eval_idempotency_and_visual_model` → `003_drop_eval_legacy_compat_columns` → `004_drop_legacy_runtime_artifacts`（详见 [迁移说明](../../migrations/README.md)）：[基线迁移](../../migrations/versions/001_baseline.py) 执行 [基线 SQL](../../migrations/sql/001_baseline.sql)，后续增量迁移按顺序追加。

## 数据归属

| 业务域 | 主要表 | 读取规则 |
| --- | --- | --- |
| 身份和组织 | `tenants`、`users`、`org_nodes`、`memberships`、`sessions` | 会话绑定主体版本。用租户和组织关系推导访问范围。 |
| 文档与检索 | `documents`、`document_versions`、`chunks`、`knowledge_mentions`、`embedding_cache` | 文档版本保留原件指针和提取正文。切片记录原文页码，已发布文档按来源、密级和个人授权过滤。 |
| 审批与授权 | `approvals`、`document_grants`、`metric_grants` | 审批和明确授权均按租户处理，读取时复核对象及期效。 |
| 异步任务 | `jobs`、`task_events`、`task_outbox`、`task_reviews`、`worker_heartbeats` | 任务按租户与发起人归属，执行版本和租约用于隔离重试。结果与事件按当前资料权限读取。 |
| 经营数据 | `metrics`、`products`、`skus`、`channels`、`orders`、`after_sales`、`stock` | ChatBI 通过获授权的指标模板执行只读查询，结果保留指标来源。实时订单和库存也可经企业网关读取。 |
| 记忆与摘要 | `conversation_digests` | 会话摘要按租户、发起人与会话唯一；只存已核验结论与来源文档编号，不作为回答证据。 |
| 审计与轨迹 | `audit_events`、`model_calls`、`task_spans` | 通过任务编号、执行版本和 Trace ID 查调用步骤、用量和诊断。 |
| 评测 | `eval_datasets`、`eval_dataset_cases`、`eval_profiles`、`eval_runs`、`eval_case_results`、`eval_run_reports`、`eval_baselines`、`eval_audit_logs` | 数据集按 `version`/`suite`/`content_sha256`/`source_corpus_sha256` 登记版本，由 `status`（`draft`/`frozen`/`archived`）管理生命周期，规范化用例明细独立存于 `eval_dataset_cases`；批次记录发起人、`scope`、`dataset_version`、算法版本（`profile_id`）、`metric_schema_version`、门禁与主指标；`eval_run_reports` 存原始报告对象位置与 sha256；`eval_baselines` 按数据集版本 + 口径 + 执行方式保留 active 基线与历史；`eval_audit_logs` 记录受控写入。批次、明细与数据集同事务写入，可按数据集版本和批次追溯。 |

系统管理员可按发起人查本租户轨迹。资料正文和业务结果另行校验权限。[访问规则](../../src/taozhi/infrastructure/persistence/access_repo.py) · [轨迹查询](../../src/taozhi/application/services/trace_service.py)

## 文档版本与执行记录

```mermaid
erDiagram
    TENANTS ||--o{ USERS : "账号"
    TENANTS ||--o{ DOCUMENTS : "资料"
    DOCUMENTS ||--o{ DOCUMENT_VERSIONS : "修订"
    DOCUMENT_VERSIONS ||--o{ CHUNKS : "逐页切片"
    USERS ||--o{ JOBS : "发起"
    JOBS ||--o{ TASK_EVENTS : "阶段与流式输出"
    JOBS ||--o{ TASK_SPANS : "执行节点"
    USERS ||--o{ EVAL_RUNS : "评测归属"
    EVAL_DATASETS ||--o{ EVAL_DATASET_CASES : "用例明细"
    EVAL_DATASETS ||--o{ EVAL_RUNS : "数据集版本"
    EVAL_PROFILES ||--o{ EVAL_RUNS : "算法版本"
    EVAL_RUNS ||--o{ EVAL_CASE_RESULTS : "逐例判定"
    EVAL_RUNS ||--o| EVAL_RUN_REPORTS : "原始报告对象"
    EVAL_RUNS ||--o{ EVAL_BASELINES : "锁定基线"
```

- `documents.current_version` 指向当前版本。`acl_version` 用于判断历史引用及缓存的权限有效性。原件由附件存储适配器按租户保存。
- `chunks.embedding` 使用 pgvector，页面引用按切片的文档版本和页码展示。文本检索和向量检索使用同一份可读文档范围。[向量索引](../../migrations/sql/001_baseline.sql) · [文档仓储](../../src/taozhi/infrastructure/persistence/document_repo.py)
- 测试库 `ecom_test` 与生产库同构，连接串固定在 `config/test.env`，用 `make migrate-test` 迁移；集成测试会清空该库的租户与业务数据。
- `jobs.run_version` 区分同一任务的尝试。SSE 通过递增事件编号恢复。`task_spans` 保存节点的父子关系与经过筛选的诊断，评测可以引用对应 Trace ID。[基线迁移](../../migrations/versions/001_baseline.py)
- 评测中心结构（迁移 `001`–`004`）：`eval_datasets` 含 `suite`、`content_sha256`、`source_corpus_sha256`、`status`（`draft`/`frozen`/`archived`）、`source='live'` 与 `metadata`；`eval_dataset_cases` 按 `(dataset_id, suite, case_id)` 主键存储规范化用例及 `canonical_case_id`、`capability`、`category`、`qtype`、`difficulty`、`track` 分面；`eval_runs` 含 `scope`（full/quick/retrieval/adversarial/behavior）、`mode='live'`、`dataset_version`、`dataset_snapshot_id`、`run_seq`、`parent_run_id`、`trigger_note`、`metric_schema_version`；`eval_case_results` 补充 `canonical_case_id`、`capability`、`difficulty`、`track`、`error_kind` 与 `metric_scores`；`eval_dataset_snapshots`/`eval_dataset_snapshot_cases` 按「评测类型 + 数据集版本」固化不可变内容快照，同一分组 `run_seq` 唯一；`eval_profiles` 以 `version_no`、`digest`、`git_sha`、`dataset_version` 标识不可变算法版本，并对 `digest` 与 `version_no` 建唯一索引；`eval_run_reports` 存原始报告对象键、sha256、字节数；`eval_baselines` 存 active + 历史，同一数据集版本 + 口径 + 执行方式（`mode='live'`）只允许一条 active；`jobs.kind` 含 `evaluation`，`jobs.state` 为 `queued`/`running`/`review`/`completed`/`cancelled`/`failed`/`rejected`，由 Worker 执行评测；`eval_audit_logs.action` 含 `register_dataset`、`register_profile`、`trigger_run`、`publish_run`、`set_baseline`、`purge_data` 与 `update_dataset_status`。[迁移说明](../../migrations/README.md)
