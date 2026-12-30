# 测试

企业边界与回归测试，使用 pytest 组织，统一通过 `make test` 执行；远端 CI 调用同一组 Makefile 目标。

- 测试环境只有一份定义：仓库内 `config/test.env`，`ECOM_MODE=test` 时由配置层自动解析，`make test` 会带上该模式；
- 测试库固定为 `ecom_test`，连接串不含口令；口令由宿主的 `PGPASSWORD` 注入，本地取 `.env`，远端 CI 用服务占位符；
- 首次使用或结构变更后先执行 `make migrate-test` 迁移测试库；集成测试会清空该库的租户与业务数据；
- 用例自行构造事实，不读取 `data/` 下的企业资料（`conftest.py` 保留 `reset_and_seed_test_db` 通用入口，已移除未使用的 `seed_test_database_fixture`）；
- `slow` 标记用例默认排除，由 `-m 'not slow'` 控制；
- 分层与仓库守卫分别由 `test_layering.py`（含已删除层与退役运行时符号回流拦截）、`test_repository_guard.py`、`test_rag_legacy_removed.py`、`test_comment_policy.py`（禁止非 docstring/JSDoc 注释，允许可选 docstring/JSDoc）、`test_development_checks.py` 与 `test_docs_checks.py`（公开文档链接、路径、发布文档结构索引与零豁免变更同步门禁）约束；
- `test_env_contracts.py` 与 `test_test_environment.py` 约束环境模板覆盖、业务代码禁止散落 `os.getenv`/`os.environ` 读取、测试环境免密、解析路径正确，以及远端工作流不得自行声明测试变量；
- `test_ports_contracts.py` 约束领域端口（含 `AgentRuntime`、`ModelRuntime.resolve_endpoint`、`MemorySystem` 大类门面、RAG 与 Agent 调研可插拔策略协议）同时接受正式适配器与替身桩；
- `test_tool_side_effect_policy.py` 校验工具副作用治理策略（只读超时重试、无幂等键写操作严格单次执行并标 `unknown`、带稳定业务幂等键同键重试与确定性键生成）；
- `test_entry_gateway.py` 校验 L0-L3 级联统一入口网关（L0 硬规则/精确编码/显式指令秒杀、L1 向量语义拦截与飞轮锚点回灌、L2 `need_rewrite` 防过度改写与实体并集补齐、L3 缺槽位转 `clarify`、RAG/BI/Research 全入口直连 `resolve_entry` 及退役 `research.router.dispatch` 清理）；
- `test_research_domain.py`、`test_research_lead_team.py` 与 `test_durable_execution.py` 校验调研最小权限工具作用域（含纯文档核验禁用深读与时钟越界）、Lead Team 任务板循环（含 `find_completed_artifact` 工件查询契约）、并行上限、停止守卫、两部分编排 `context_brief` 透传、`StepArtifact` 跨版本零 LLM/工具幂等复用及离线确定性重放验证；
- `test_knowledge_grounding.py`、`test_prompt_catalog.py`、`test_rag_query_planner.py` 与 `test_retrieval.py` 覆盖数字/时点/负数/连等/LaTeX/中文算符核验、Prompt 目录冻结摘要（含 `RAG_PROMPTS v7` 电商特定角色）与运行/评测隔离、多文档上下文轮转打包、ANN 精确短语豁免与精确编码/图表检索提权（含 ES/向量全空时本地全量回落）、规则图表复合子查询及生成首包前重试；
- `test_enterprise_knowledge_governance.py`、`test_compose_startup.py`、`test_startup_gate.py`、`test_kafka_queue.py` 与 `test_middleware_resilience.py` 覆盖 MinerU 解析渲染与客户端契约、小显存动态卸载策略、Kafka 并发背压消费、Outbox 锁外投递、过期租约任务回收重入队、WSL2 宿主机网络与中间件回环绑定、`.dockerignore` 排除清单、解析服务容器编排门禁、API/Worker 分角色启动闸门、ES Outbox 原子回填与去双写、MinIO 公网端点签名、SSE 鉴权 5s 节流及 `/api/health` 降级状态上报；
- `test_user_display_names.py`、`test_frontend_api.py`、`test_evaluation_metrics_catalog.py`、`test_evaluation_api_contracts.py` 与 `test_evaluation_center_v2.py` 校验全角色展示名解析（审批、审计、知识缺口、评测指标目录、评测基线 201 创建与 `response_model` 离线契约/配置/批次）及前端内部代号屏蔽。
