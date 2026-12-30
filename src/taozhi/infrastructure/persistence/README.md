# 持久化仓储 (`infrastructure/persistence`)

封装 PostgreSQL 连接池管理、LangGraph 检查点存储以及业务、权限、任务、轨迹、评测与维护全套 SQL 仓储。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 PostgreSQL 持久化仓储与受控查询包 |
| `access_repo.py` | 实时权限核验与主体加载仓储（租户纪元、文档/指标读写与下载权限） |
| `admin_repo.py` | 租户、组织节点（含全量节点名查询 `list_all_org_nodes`）、用户账号、会话吊销、审批工作流与审计日志（关联操作人展示名）仓储 |
| `auth_repo.py` | 登录认证、限流计数、用户加锁校验与会话持久化 SQL 仓储 |
| `bi_repo.py` | ChatBI 维度表与已发布语义层指标目录仓储 |
| `business_data_repo.py` | 经营合成数据仓储，批量写入渠道、商品、SKU、订单、售后与库存 |
| `checkpoints.py` | 提供工作流共用的 PostgreSQL LangGraph 检查点器 `postgres_checkpointer` |
| `conversation_digest_repo.py` | 按租户、用户与会话维护唯一会话摘要记录（`load`、`upsert`） |
| `database.py` | 管理自适应 Worker 并发规模的 PostgreSQL 连接池（含 TCP keepalives、`lock_timeout`、`idle_in_transaction_session_timeout`）、可重入事务上下文与通用查询辅助函数 |
| `document_import_repo.py` | 实现 `DocumentImportRepository`，把 `DocumentRepository` 端口映射到 PostgreSQL |
| `document_repo.py` | 文档、版本历史（含创建人展示名）、切片、授权策略、单文档授权、实体提及与 ES Outbox（写入返回主键且失败透传回滚）SQL 仓储 |
| `eval_dataset_repo.py` | 租户评测数据集（`eval_datasets` / `eval_dataset_cases`）与不可变内容快照（`eval_dataset_snapshots`）SQL 仓储 |
| `eval_profile_repo.py` | 评测算法版本（`eval_profiles`）、基线（`eval_baselines`）与受控写入审计留痕（`eval_audit_logs`）SQL 仓储（统一关联操作人/创建人展示名） |
| `eval_run_repo.py` | 评测批次（`eval_runs`，含发起人展示名与登录名）、逐例判定（`eval_case_results`）、原始报告对象元数据、回归矩阵与分面查询 SQL 仓储（已清理历史快照回填死函数） |
| `evaluation_center_repo.py` | 评测中心运维与数据管理适配器 `EvaluationCenterRepository`（已清理无调用统计、归档列表及历史快照回填方法） |
| `job_repo.py` | 任务队列、幂等键检索（`find_job_by_idempotency_key`）、事件流、模型调用账本、执行租约与过期任务回收重入队（`reclaim_stale_jobs`）仓储 |
| `knowledge_ops_repo.py` | 企业知识问答满意度反馈与知识缺口运营处理记录（含更新人展示名）SQL 仓储 |
| `maintenance_repo.py` | 数据库建库、隔离恢复、快照导出及测试夹具初始化 SQL 适配 |
| `metric_execution.py` | 指标语义层受控执行引擎，校验参数模板并安全执行指标 SQL |
| `research_host_repo.py` | 实现 `ResearchHostRepository`，持久化调研 Host 的 Thread/Mission/Run/收件箱/交付/检查/验收与账本，并按租户编码查询启用评测账号（`active_user_id`） |
| `research_task_repo.py` | 调研子任务板（`research_subtasks` 等）的创建、认领、完成、取消与跨版本已完成步骤工件查询（`find_completed_artifact`）SQL 访问 |
| `span_repo.py` | 批量写入任务执行中的 OpenTelemetry Span（`write_spans`） |
| `trace_repo.py` | 读取租户可见的问答/调研任务轨迹、执行 Run、Span 列表与活动流 |
