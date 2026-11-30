# 淘智 · TaoZhi-EcomAgent

[![main 分支 CI](https://github.com/SenpeWang/TaoZhi-EcomAgent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SenpeWang/TaoZhi-EcomAgent/actions/workflows/ci.yml)

淘智是面向手机配件电商团队的 AI 工作台。客服可以核对商品规格、适配机型和售后条款，运营可以查询经营指标，选品团队可以跟进竞品和供货线索。

商品资料随型号、渠道和版本变化，经营数据也有各自的权限和统计口径。淘智把找资料、看数据、做调研和看评测放在同一工作台，帮助团队确认结论的依据、适用范围和待核实事项。

当前代码版本 **1.0.0**，更新记录见 [GitHub Releases](https://github.com/SenpeWang/TaoZhi-EcomAgent/releases)。

## 工作台能力

| 场景 | 可以做什么 |
| --- | --- |
| 工作概览 | 汇总当前账号可访问的资料、分析任务与待审核事项，并提供常用入口。 |
| 知识问答 | 从有权访问的企业资料中核对商品参数、机型适配和售后政策。答复附引文，资料不足或冲突时提示需要补充的依据。 |
| 数据中心 | 用自然语言查询获授权的经营指标，查看图表、结果、数据来源与统计口径。 |
| 选品调研 | 由智能体分工收集市场信息和货源线索，查看调研进度、工具调用与证据，并在执行中补充要求。 |
| 文档与任务 | 管理资料上传、版本修订和发布审核；跟踪已提交的分析任务；复核知识问答的内容与来源。 |
| 运行分析 | 轨迹中心按提问查看智能体的行动、工具调用和模型用量；系统状态查看数据库、后台任务服务与数据源的连接状态。 |
| 测评中心 | 登记算法版本与数据集版本，发起并跟踪真实评测；按概览、数据集、批次、基线与审计查看结果。 |
| 组织与权限 | 处理文档授权、密级调整与成员权限申请，维护部门架构、成员账号和岗位角色，查阅操作日志。 |

## 系统架构

[![淘智系统架构，展示工作台、API、任务执行、知识检索、运行观测与测评中心之间的关系](web/src/assets/system-architecture.svg)](web/src/assets/system-architecture.svg)

- **工作台与服务**采用 Vue 3、Element Plus 与 FastAPI。工作台通过 SSE 实时显示进度和结果；后台任务经 Kafka 事件队列投递，由带租约的 Worker 执行，启动闸门在依赖就绪后才放行 API 与 Worker。
- **知识与数据**以 PostgreSQL 管理业务记录、资料版本与权限，向量索引使用 pgvector，原件保存在 MinIO。知识问答结合关键词与向量检索，可按需启用 Elasticsearch；数据中心经指标语义层执行受控查询。
- **应用编排**使用 LangGraph 组织检索、核验、确定性问答控制和多智能体调研。工具统一结构化输出，外部通道按预算与可用性降级。
- **运行观测与测评**使用 OpenTelemetry 记录模型与工具调用，轨迹中心关联任务、执行过程和错误。测评中心用不可变数据集快照、算法版本、基线与审计记录衡量工作流表现。

## 权限、轨迹与审计

文档查阅、原件下载和外部模型处理分别按权限控制。答案引用支持回到文档版本和对应片段。店铺政策、定价、库存与订单结论以已授权的内部资料或业务记录为依据。

管理员可以在本租户内按发起人检查轨迹中心的运行记录；普通成员可以回看自己的任务，追查执行步骤以及权限范围内的来源。测评中心的数据集登记、算法版本、批次入库与设基线只允许老板和系统管理员操作，并写入评测审计日志。

## 测评中心与数据集

- 数据集按体系与版本目录管理：RAG 当前为 `rag_v3_20261124`（540 主集 + 60 红队），Agent 当前为 `agent_v5.1_20261130`（内容同 V5 主版本，仅按真实执行结果移动 track）。
- 每次评测绑定不可变的数据集内容快照并分配运行序号，算法版本由代码提交、模型与检索参数、提示词和判定器摘要固化，同一数据集可有多次可追溯的运行。
- 评测中心只接收真实执行（`live`）结果，合成回放与轨迹重评只用于本地和 CI 回归；门禁未通过的报告仍入库并标记 `gate_passed=false`。
- 运行任务由 Worker 以子进程执行，报告经对象存储入库，可在工作台查看逐例预期、实际工具步骤、判定维度与故障类型。

## 数据与语料

- `data/accessory_pdfs/`：30 份公开原版 PDF，覆盖充电器、线材、耳机、充电宝、支架、手机壳膜等品类。清单采用 `schema_version=2`，登记品类、型号、版本、适用市场、页数、SHA-256 与署名许可，文件名统一为生产级 kebab-case。[资料清单](data/accessory_pdfs/manifest.json)
- `data/corpus/`：446 份演示原件（408 份 PDF 与 38 份 Word），分布在 16 个品类目录，清单同样采用 `schema_version=2`。自行做词嵌入时，读取清单 `files` 所列路径，按原件页序切片并保留来源、型号和版本。
- 运行记录与派生索引由各环境保管，目录边界见 [数据目录说明](data/README.md)。

## 文档索引

| 要了解什么 | 文档 |
| --- | --- |
| 体验工作台 | [本地演示](documentation/quickstart/) |
| 准备资料、入库及核对答复依据 | [手机配件资料与问答](documentation/knowledge-base/) |
| 理解源码分层和数据模型 | [目录契约](STRUCTURE.md) · [数据库模型](documentation/database/) |
| 配置、部署与运维 | [部署与运维手册](documentation/deployment/) |
| 权限、审计与隔离边界 | [权限与文档治理](documentation/access-control/) |
| 场景评测、门禁与验收要求 | [质量与门控需求](documentation/quality/) |
| 运行评测、管理数据集与对照基线 | [评测指南](evals/README.md) · [基准与门禁](evals/BENCHMARK.md) · [数据集版本矩阵](evals/datasets/README.md) |
| 参与开发与提交规范 | [贡献规范](CONTRIBUTING.md) |

## 许可证

本项目代码以 **GNU Affero General Public License v3.0** 发布，全文见 [LICENSE](LICENSE)；网络提供服务时同样适用，需向使用者提供对应源码。

第三方组件保留各自许可：PyMuPDF 采用 AGPL-3.0 或 Artifex 商业授权，RapidOCR 与 OpenCV 采用 Apache-2.0，onnxruntime、LangChain 与 FastAPI 采用 MIT。语料资料的署名与适用许可随条目登记，见 [PDF 署名与许可](data/accessory_pdfs/README.md)。
