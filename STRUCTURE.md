# 项目结构与目录契约

本文件登记公开目录及职责。新增、删除或移动目录必须在同一提交修改目录表、README 结构和所有相关引用；提交检查拒绝未登记目录。

## 公开目录登记

| 目录 | 职责 |
| --- | --- |
| `.github/` | GitHub 检查及中文问题反馈，不使用 PR 模板 |
| `.github/ISSUE_TEMPLATE/` | 中文 Bug、功能、文档与使用问题表单 |
| `.github/workflows/` | main 推送触发的最小权限 CI，不自动部署 |
| `.githooks/` | 每份克隆主动启用的提交与推送门禁 |
| `config/` | 本地与远端 CI 共用的测试环境定义，不含任何凭据 |
| `documentation/` | 使用手册根目录，每篇手册为独立子目录，入口统一为 `README.md` |
| `docs/` | 公开运维文档与索引；私有文档放在 private 子目录并整体忽略 |
| `documentation/quickstart/` | 本地快速开始与首次体验手册 |
| `documentation/knowledge-base/` | 资料准备、入库与答复依据手册 |
| `documentation/database/` | 数据模型、索引与迁移手册 |
| `documentation/deployment/` | 配置、部署与运维手册 |
| `documentation/access-control/` | 权限、审计与隔离边界手册 |
| `documentation/quality/` | 场景级质量、决策门控与验收需求手册 |
| `migrations/` | Alembic 环境 |
| `migrations/versions/` | 只追加已验证的数据库升级版本 |
| `scripts/` | 部署、数据管理、构建与运维；不含评估逻辑 |
| `src/` | Python 源码根目录 |
| `src/taozhi/` | 淘智 (TaoZhi) 智能体工程核心根包 |
| `src/taozhi/domain/` | 领域层：核心实体、权限规则、口令策略、注入防线、排序切片与数学/引文校验（零外部框架） |
| `src/taozhi/infrastructure/` | 基础设施层：数据库、知识、MCP、Kafka 队列及实时业务网关 |
| `src/taozhi/infrastructure/persistence/` | PostgreSQL 连接、业务仓储、受控指标 SQL 和工作流检查点 |
| `src/taozhi/infrastructure/knowledge/` | 文档解析、附件存储、混合检索、索引与语义缓存 |
| `src/taozhi/infrastructure/mcp/` | 电商与情报类标准 MCP 协议服务端（tools/list & tools/call）与智能体客户端适配器 |
| `src/taozhi/observability/` | 在线任务的 OpenTelemetry 采集、中文诊断和 Span 批量投递 |
| `src/taozhi/ai/` | 大模型客户端、用量统计与结构化输出解析 |
| `src/taozhi/core/` | 核心引擎与底层基础设施 |
| `src/taozhi/core/agent/` | 智能体运行时核心：Piagent `AgentSession` 会话组合根、隔离沙箱（Scratch / Artifacts）与工作区通信协议 |
| `src/taozhi/core/tools/` | 原子工具集与统一结构化 ToolOutcome / 行边界截断工具 |
| `src/taozhi/core/memory/` | 租户物理隔离长效记忆库与上下文检索服务 |
| `src/taozhi/application/` | 应用层：业务用例服务、RAG 问答工作流与多智能体自主调研执行图 |
| `src/taozhi/application/bi/` | 指标意图识别、受控问数工作流、工作台概览与经营看板查询 |
| `src/taozhi/application/common/` | 应用层公共任务守卫、Token 用量聚合与 OpenTelemetry 节点埋点 |
| `src/taozhi/application/documents/` | 文档上传、版本、授权和审批用例，包含 Worker 的解析索引与送审 |
| `src/taozhi/application/evaluation/` | 评测任务执行：Worker 内运行器子进程、进度回传、取消与超时、报告自动入库 |
| `src/taozhi/application/rag/` | 知识问答工作流、受控问数分发、查询扩展与引文发布 |
| `src/taozhi/application/research/` | 调研任务执行、会话查询与中途干预，包含协调器、并行子智能体和研报合成 |
| `src/taozhi/application/services/` | 账号审批、任务生命周期、流式输出、工具调用、轨迹与评测查询 |
| `src/taozhi/orchestration/` | 编排辅助层：知识问答确定性控制器与离散决策引擎 |
| `src/taozhi/schemas/` | 接口 DTO 层：Pydantic 请求验证模型（认证、管理、文档、任务与工具） |
| `src/taozhi/server/` | 接口适配层：FastAPI 应用装配、Session/CSRF 认证与 Worker 租约守护进程 |
| `src/taozhi/server/routers/` | 接口路由层：系统监控、认证、组织审批、文档与任务 SSE 分领域 HTTP 路由 |
| `evals/` | 评估模块（独立单元）：口径说明、数据集、指标、运行器、基线与报告 |
| `evals/rag_eval/` | 企业知识库 RAG 三层评测运行器、质量门禁与实战测评记录（`测评记录.md`） |
| `evals/agent_eval/` | 自治多智能体能力、工具调用、可观测评测体系与实战测评记录（`测评记录.md`） |
| `evals/baseline/` | 基线演进快照：逐次跑批的基线数据记录，可修订，随代码进 Git |
| `evals/center/` | 评测中心入库编排：数据集登记、报告校验发布、算法版本、基线与历史回填（`cli.py` 提供 register/publish/baseline/backfill/check） |
| `evals/dataset/` | 独立评测数据包：规格、契约校验、确定性生成与幂等灌库 |
| `evals/dataset/spec/` | V2 数据包规格（组织/夹具/语料/模板） |
| `evals/dataset/spec_v3/` | V3 数据包规格（6 大类 × 6 用途场景），唯一事实来源 |
| `evals/datasets/` | 评测数据集按 `rag_<版本>` / `agent_<版本>` 目录管理，随代码进 Git 可 diff |
| `evals/datasets/rag_v1_20261123/` | RAG V1 历史只读数据集（180 主集 + 18 对抗） |
| `evals/datasets/agent_v1_20261123/` | Agent V1 历史只读数据集（12 合成回放） |
| `evals/datasets/rag_v2_20261124/` | RAG V2 历史只读数据集（200 主集 + 30 对抗） |
| `evals/datasets/agent_v2_20261124/` | Agent V2 历史只读数据集（190 合成回放） |
| `evals/datasets/rag_v3_20261124/` | RAG V3 历史只读数据集（540 主集 + 60 红队、91 语料） |
| `evals/datasets/rag_v4_20261202/` | RAG V4 当前数据集（200 主集 + 20 红队、91 语料，沿用 spec_v3 检查点） |
| `evals/datasets/agent_v3_20261124/` | Agent V3 历史只读数据集（600 合成回放 + 10 实测，工具名旧契约） |
| `evals/datasets/agent_v4_20261125/` | Agent V4 历史回归集（24 例合成回放，工具名旧契约，只读） |
| `evals/datasets/agent_v4_20261129/` | Agent V4 回归集重切版（24 例，工具名 search_1688） |
| `evals/datasets/agent_v5_20261129/` | Agent V5 主版本数据集（600 合成回放 + 10 实测，工具名 search_1688） |
| `evals/datasets/agent_v5.1_20261130/` | Agent V5.1 次版本（minor）（内容同 V5，仅按 live 结果移动 track） |
| `evals/reports/` | 运行产物不入库（.gitignore 全忽略） |
| `evals/tests/` | 评估代码自身的单元测试，必须进 CI |
| `tests/` | 单元与企业边界验收，测试事实自行构造 |
| `data/` | 公开配件 PDF、演示原件（PDF/Word）与评测资产，以及各环境的数据存放位置 |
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

README.md 提供项目入口和文档索引，CONTRIBUTING.md 提供开发与提交规范。LICENSE 声明项目采用 AGPL-3.0。Makefile 提供维护命令，Dockerfile 定义构建目标，Compose 文件描述应用及中间件拓扑。Alembic 管理表结构版本，依赖锁文件用于复现验证。代码、格式和提交消息由 ESLint、Prettier、Commitlint 及仓库检查脚本验证。[部署手册](documentation/deployment/) · [GitHub CI](.github/workflows/ci.yml)

AGENTS.md 是维护者的协作约定，随仓库版本化；本机个人学习文档放在已被整体忽略的 docs 私有子目录，公开文档不链接私有目录。`config/test.env` 是本地与远端 CI 共用的测试环境定义，库里只有模式、租户与免密连接串，口令由宿主的 `PGPASSWORD` 注入。

## 资料与运行数据

| 用途 | 本机位置 |
| --- | --- |
| 公开配件 PDF 与许可清单 | data/accessory_pdfs/ |
| 厂商配件参考原件与内部清单 | data/private/accessory_pdfs/ |
| 待授权入库资料 | data/incoming/<tenant_id>/ |
| 本机演示原件（PDF/Word） | data/corpus/<category>/ |
| 已入库私有原件 | data/private/<mode>/ |
| 日志、验证截图与任务证据 | data/runtime/ |
| 授权业务导出 | data/reports/<tenant_id>/ |
| 检索、向量及图谱 | data/index/、data/embeddings/、data/graph/ |
| 旧业务数据库迁移来源 | data/archive/ |
| 明确请求的备份 | data/backups/ |

公开 PDF 随来源和许可清单提交。厂商参考资料的本机副本、企业附件、业务数据库和各环境生成物由对应环境保管。工作台中文档的阅读、下载和外部模型处理由应用权限控制。[数据用途与导入](data/README.md)

## 依赖与同步

FastAPI 和 Worker 进入应用用例。应用层调用领域规则及基础设施。领域层接收业务数据并完成权限和事实判定，数据库、网络与模型访问由基础设施处理。文档的解析、审批和发布共用现有版本和权限门禁，HyDE 的许可及模型预算由问答用例核对。

Vue 工作台装配业务入口并管理当前会话。业务模块组合领域页面与状态，向公共 HTTP 和 SSE 层传入各自的响应契约。跨页面共享同一套会话取消、CSRF、分页和事件流机制。

PostgreSQL 保存在线状态、任务队列和 outbox。原件存入 MinIO 的 `ecom-private` 桶或本机私有目录。Kafka 的 `ecom.tasks` 分发任务编号，Worker 可通过数据库轮询领取。文档检索先圈定当前用户可读资料，再融合 Elasticsearch BM25 和 pgvector ANN 结果，并保留本地检索路径。

新增目录时登记职责。路径调整时同步更新接口、脚本、评测和测试的引用。CI 使用实际提交树校对目录登记。
