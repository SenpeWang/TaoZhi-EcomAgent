# 项目结构与目录契约

本文件登记公开目录及职责。新增、删除或移动目录必须在同一提交修改目录表、README 结构和所有相关引用；提交检查（`scripts/check_repository.py`）拒绝未登记目录及缺少 `README.md` 或 `AGENTS.md` 的已跟踪目录。

## 公开目录登记

| 目录 | 职责 |
| --- | --- |
| `.github/` | GitHub 检查及中文问题反馈，不使用 PR 模板 |
| `.github/ISSUE_TEMPLATE/` | 中文 Bug、功能、文档与使用问题表单 |
| `.github/workflows/` | main 推送触发的最小权限 CI，不自动部署 |
| `.githooks/` | 每份克隆主动启用的提交与推送门禁 |
| `config/` | 本地与远端 CI 共用的测试环境定义，不含任何凭据 |
| `docs/` | 统一公开文档根目录：使用手册、架构规格、算法演进记录；私有文档放在 private 子目录并整体忽略 |
| `docs/quickstart/` | 本地快速开始与首次体验手册 |
| `docs/knowledge-base/` | 资料准备、入库与答复依据手册 |
| `docs/database/` | 数据模型、索引与迁移手册 |
| `docs/deployment/` | 配置、部署与运维手册 |
| `docs/access-control/` | 权限、审计与隔离边界手册 |
| `docs/quality/` | 场景级质量、决策门控与验收需求手册 |
| `docs/architecture/` | 分层架构、application ports 与 SDD 规格 |
| `docs/release/` | RAG 与 Agent 算法演进发布根目录（总约束 `AGENTS.md` 与总索引 `README.md`） |
| `docs/release/rag/` | RAG 问答与检索算法演进发布子目录（每次修改新增独立版本文档，受 `rag/AGENTS.md` 约束） |
| `docs/release/agents/` | Agent 调研与协同算法演进发布子目录（每次修改新增独立版本文档，受 `agents/AGENTS.md` 约束） |
| `migrations/` | Alembic 环境 |
| `migrations/versions/` | 只追加已验证的数据库升级版本（`001_baseline` → `002_eval_idempotency_and_visual_model` → `003_drop_eval_legacy_compat_columns` → `004_drop_legacy_runtime_artifacts` → `005_production_rag_and_memory` → `006_bi_job_kind` → `007_enterprise_knowledge_governance` → `008_semantic_cache_production_indexes`） |
| `migrations/sql/` | 基线建表 SQL，由 `001_baseline` 迁移执行 |
| `scripts/` | 部署、数据管理、评测数据集契约校验（`validate_eval_datasets.py`）、公开文档与同步门禁（`check_docs.py`）、构建与运维；不含评估逻辑 |
| `src/` | Python 源码根目录 |
| `src/taozhi/` | 淘智 (TaoZhi) 智能体工程核心根包 |
| `src/taozhi/domain/` | 领域层：核心实体、权限规则、口令策略、注入防线、排序切片与数学/引文校验（零外部框架） |
| `src/taozhi/domain/agent/` | 智能体领域公共契约：`AgentStop`、`AgentTool`、`AgentEvent`、`AgentResult`、`ToolExecution` 与隔离协议 `WorkspaceMode` |
| `src/taozhi/infrastructure/ai/` | AI Provider 注册表、OpenAI-compatible 适配器与端点解析；唯一模型访问实现 |
| `src/taozhi/infrastructure/agent/` | 智能体运行核基础设施：`loop` 唯一 Turn 循环、`harness` 工具账本、`workspace` 隔离工作区、`session` 会话与 `DefaultAgentRuntime` |
| `src/taozhi/infrastructure/` | 基础设施层：数据库、知识、MCP、Kafka 队列及实时业务网关 |
| `src/taozhi/infrastructure/persistence/` | PostgreSQL 连接、业务仓储、受控指标 SQL 和工作流检查点 |
| `src/taozhi/infrastructure/knowledge/` | 文档解析、附件存储、混合检索、索引与语义缓存 |
| `src/taozhi/infrastructure/mcp/` | 电商与情报类标准 MCP 协议服务端（tools/list & tools/call）与智能体客户端适配器 |
| `src/taozhi/infrastructure/rag/` | RAG 端口适配器与运行时配置 |
| `src/taozhi/infrastructure/observability/` | 在线任务的 OpenTelemetry 采集、中文诊断和 Span 批量投递 |
| `src/taozhi/infrastructure/tools/` | 原子工具集与统一结构化 ToolOutcome / 行边界截断工具 |
| `src/taozhi/infrastructure/memory/` | 租户物理隔离长期记忆库：文件锁原子写入、召回排序适配与会话摘要持久化 |
| `src/taozhi/application/` | 应用层：业务用例服务、RAG 问答工作流与多智能体自主调研执行图 |
| `src/taozhi/domain/ai/` | AI 层公共类型与 Provider 契约：Model、Context、Message、Tool、StreamEvent、Usage |
| `src/taozhi/domain/interfaces/` | 领域接口：文档、模型、搜索、评测与通用契约 |
| `src/taozhi/application/bi/` | 指标意图识别、受控问数工作流、工作台概览与经营看板查询 |
| `src/taozhi/application/common/` | 应用层公共任务守卫、Token 用量聚合与 OpenTelemetry 节点埋点 |
| `src/taozhi/application/documents/` | 文档上传、版本、授权和审批用例，包含 Worker 的解析索引与送审 |
| `src/taozhi/application/evaluation/` | 评测任务执行：Worker 内运行器子进程、进度回传、取消与超时、报告自动入库 |
| `src/taozhi/application/memory/` | 记忆分层：任务工作记忆、短期上下文窗口、预算压缩与长期记忆召回渲染 |
| `src/taozhi/application/rag/` | 知识问答工作流、受控问数分发、查询扩展与引文发布 |
| `src/taozhi/application/research/` | 调研任务执行：Lead 策略（board/context/actions 分层）、子智能体、速答、统一证据与进度构建、Team 任务板与研报合成 |
| `src/taozhi/application/research/host/` | 调研 Host：Router 派工、Mission/Worker/Thread/Run、持久收件箱、交付/检查/独立验收与操作账本 |
| `src/taozhi/application/services/` | 账号审批、任务生命周期、流式输出、工具调用、轨迹与评测查询 |
| `src/taozhi/application/orchestration/` | 应用编排：知识问答确定性控制器与离散决策引擎 |
| `src/taozhi/interface/schemas/` | 接口 DTO 层：Pydantic 请求验证模型（认证、管理、文档、任务与工具） |
| `src/taozhi/interface/` | 接口适配层：FastAPI 应用装配、Worker 守护进程与组合根 |
| `src/taozhi/interface/routers/` | 接口路由层：系统监控、认证、组织审批、文档与任务 SSE 分领域 HTTP 路由 |
| `evals/` | 评估模块（独立单元）：口径说明、数据集、指标、运行器、基线与报告 |
| `evals/rag_eval/` | 企业知识库 RAG 三层评测运行器、质量门禁与实战测评记录（`测评记录.md`） |
| `evals/agent_eval/` | 自治多智能体能力、工具调用、可观测评测体系与实战测评记录（`测评记录.md`） |
| `evals/center/` | 评测中心入库编排：数据集登记、报告校验发布、算法版本、基线与清理（`cli.py` 提供 register/publish/baseline/purge/check） |
| `evals/datasets/` | 评测数据集按 `rag_<版本>` / `agent_<版本>` 目录管理，随代码进 Git 可 diff |
| `evals/datasets/rag_v1_20261203/` | RAG 第一版数据集（180 主集 + 20 红队，基于 50 份企业 PDF） |
| `evals/datasets/agent_v1_20261203/` | Agent 第一版数据集（52 调研 + 28 合成回放 + 20 安全） |
| `evals/tests/` | 评估代码自身的单元测试，必须进 CI |
| `tests/` | 单元与企业边界验收，测试事实自行构造 |
| `data/` | 当前 50 份正式企业 PDF 文档、清单与评测/运行数据存放位置 |
| `data/documents/` | 50 份企业知识库演示 PDF、原件清单与排版手稿 |
| `web/` | 前端依赖、锁与构建配置 |
| `web/src/` | Vue 工作台入口与前端源码 |
| `web/src/app/` | 工作台装配、会话、导航及全局样式 |
| `web/src/assets/` | 静态图片与品牌图标资源 |
| `web/src/shared/` | 同源 HTTP、SSE、游标分页和通用展示组件 |
| `web/src/features/` | 按业务组织的页面、状态和接口契约 |
| `web/src/features/administration/` | 账号、组织、审批及权限管理 |
| `web/src/features/bi/` | 经营看板与指标图表 |
| `web/src/features/documents/` | 资料上传、版本、详情和授权入口 |
| `web/src/features/observability/` | 执行轨迹、诊断及评测中心 |
| `web/src/features/tasks/` | 任务列表、知识问答、调研会话与任务事件订阅 |

## 根文件

README.md 提供项目入口和文档索引，CONTRIBUTING.md 提供开发与提交规范。LICENSE 声明项目采用 AGPL-3.0。Makefile 提供维护命令，Dockerfile 定义构建目标，Compose 文件描述应用及中间件拓扑。Alembic 管理表结构版本，依赖锁文件用于复现验证。代码、格式、公开文档同步和提交消息由 Ruff、ESLint、Prettier、Commitlint 及仓库/文档检查脚本验证。[部署手册](docs/deployment/) · [GitHub CI](.github/workflows/ci.yml)

AGENTS.md 是维护者的协作约定，随仓库版本化；本机个人学习文档放在已被整体忽略的 docs 私有子目录，公开文档不链接私有目录。`config/test.env` 是本地与远端 CI 共用的测试环境定义，库里只有模式、租户与免密连接串，口令由宿主的 `PGPASSWORD` 注入。

## 资料与运行数据

| 用途 | 本机位置 |
| --- | --- |
| 厂商配件参考原件与内部清单 | data/private/accessory_pdfs/ |
| 待授权入库资料 | data/incoming/<tenant_id>/ |
| 已入库私有原件 | data/private/<mode>/ |
| 日志、验证截图与任务证据 | data/runtime/ |
| 授权业务导出 | data/reports/<tenant_id>/ |
| 检索、向量及图谱 | data/index/、data/embeddings/、data/graph/ |
| 旧业务数据库迁移来源 | data/archive/ |
| 明确请求的备份 | data/backups/ |

企业 PDF 原件与文档清单随仓库提交。厂商参考资料的本机副本、企业附件、业务数据库和各环境生成物由对应环境保管。工作台中文档的阅读、下载和外部模型处理由应用权限控制。[数据用途与导入](data/README.md)

## 依赖与同步

FastAPI 和 Worker 进入应用用例。应用层调用领域规则及基础设施。领域层接收业务数据并完成权限和事实判定，数据库、网络与模型访问由基础设施处理。文档的解析、审批和发布共用现有版本和权限门禁，HyDE 的许可及模型预算由问答用例核对。

Vue 工作台装配业务入口并管理当前会话。业务模块组合领域页面与状态，向公共 HTTP 和 SSE 层传入各自的响应契约。跨页面共享同一套会话取消、CSRF、分页和事件流机制。

PostgreSQL 保存在线状态、任务队列和 outbox。原件存入 MinIO 的 `ecom-private` 桶或本机私有目录。Kafka 的 `ecom.tasks` 分发任务编号，Worker 可通过数据库轮询领取。文档检索先圈定当前用户可读资料，再融合 Elasticsearch BM25 和 pgvector ANN 结果，并保留本地检索路径。

新增目录时登记职责，并为每个已跟踪目录（含 `data/` 子目录）提供 `README.md` 或 `AGENTS.md`。路径调整时同步更新接口、脚本、评测和测试的引用。CI 使用实际提交树校对目录登记与文档门禁。
