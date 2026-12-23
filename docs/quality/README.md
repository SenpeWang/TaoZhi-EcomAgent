# 场景级质量、决策门控与验收需求

本手册把「场景级评测、发版门禁、证据与门控、验收举证」类岗位要求，收敛为本仓库可执行、可验收的需求条目。评测口径与指标定义仍以 [基准与门禁](../../evals/BENCHMARK.md) 为唯一来源；本手册只回答三件事：**评测什么、门禁在哪一层拦住、证据如何举证**。

需求条目逐条标注实现状态：`已实现`（代码/命令可直接核对）、`部分实现`（有能力但不成体系）、`需求`（尚未实现，作为后续验收依据）。

## 1. 范围与责任边界

| 项 | 说明 |
| --- | --- |
| 覆盖范围 | 场景级评测集与 Golden Case、发版质量门禁、证据包与停止条件、决策门控（降级/拦截/转人工）、评测与门控接入 CI 与发布、决策轨迹与验收材料、缺陷与版本质量报告、在线效果口径、记忆与经验治理 |
| 不覆盖 | 模型选型与价格谈判、业务系统内部实现、客户合同条款；具体指标计算口径以 `evals/BENCHMARK.md` 为准 |
| 责任边界 | 本手册是需求与验收依据；实现状态以代码为准，文档不把未实现能力写成现状 |

## 2. 术语

| 术语 | 含义 |
| --- | --- |
| 场景级评测集 | 按业务场景组织、带期望行为与判定规则的用例集合，随版本进 Git |
| Golden Case | 被冻结、作为回归基准的关键用例；变更须评估可比性 |
| 证据包 | 一次结论所依赖的数据版本、模型/算法版本、约束与规则结果、引用证据、停止原因与人工确认记录 |
| 停止条件 | 系统主动终止或转交的显式原因（完成、取消、超时、轮次上限、证据不足等） |
| 决策门控 | 在输出前执行的判定：超适用域降级、证据缺失拦截、风险分级转人工 |
| 决策轨迹 | 可回放的执行记录（任务、步骤、模型与工具调用、门控结论、Trace ID） |
| 算法版本 | 代码提交 + 模型标识 + 检索参数 + Prompt 源摘要 + 判定器摘要构成的不可变快照 |
| 回标 | 用新证据或人工确认重新标注历史经验条目，只追加、不改写历史 |
| 晋级 | 经验/技能条目从草稿到生效的状态迁移，需样本量与人工确认双条件 |
| 采纳率 / 根因正确率 | 在线效果类指标，判定规则见第 9 节 |

## 3. 现状映射

| 能力 | 现有实现 | 状态 | 主要差距 |
| --- | --- | --- | --- |
| 评测集与版本 | [评测数据集描述符](../../evals/datasets/rag_v1_20261203/dataset.json)（含显式 `dataset_id`、`validation` 契约与 `source_corpus_sha256`）、`eval_datasets.content_sha256`、`eval_dataset_cases` 独立用例存储、`status` 生命周期（`draft`/`frozen`/`archived`）、`GET /api/evaluations/datasets/diff`、[数据库手册](../database/README.md) | 已实现 | 场景级用例继续扩充 |
| 自动化回归与门禁 | [基准与门禁](../../evals/BENCHMARK.md) 三类门禁语义、`make test`、`make evals-agent-replay`（`validate_eval_datasets.py --check`）、[CI](../../.github/workflows/ci.yml) | 已实现（离线/合成） | 在线层门禁需人工触发与举证模板 |
| 批次与基线管理 | 评测中心：`eval_runs`（含 `metric_schema_version` 口径隔离）、`eval_profiles`、`eval_baselines`、`eval_run_reports`、`eval_dataset_cases`，`/runs/matrix` 回归矩阵、`/runs/{run_id}/facets` 多维分面、`make evals-center-register`、`make evals-center-check` | 已实现 | 验收报告导出 |
| 停止条件 | [调研领域停止判定](../../src/taozhi/domain/research.py)（`StopReason`/`evaluate_hard_stop`）、[检索决策](../../src/taozhi/domain/rag_verification.py)（`RetrievalDecision`） | 已实现 | 统一写入证据包并导出 |
| 证据不足拦截 | [证据缺口答复](../../src/taozhi/domain/knowledge_answer.py)（`insufficient_evidence`）、引文/数字核验 | 已实现 | 门控结论统一留痕 |
| 越权与边界拦截 | [调研领域规则](../../src/taozhi/domain/research.py)（工具白名单、预算与派工授权）、工具调用边界判定 | 已实现 | — |
| 风险分级转人工 | 任务审核 `task_reviews`、资料权限申请 `approvals`、[权限与审计](../access-control/README.md) | 部分实现 | 风险等级口径与门控结论关联 |
| 决策轨迹 | [运行观测](../../src/taozhi/infrastructure/observability/tracing.py)（OpenTelemetry、任务 Span、诊断事件） | 已实现 | 验收报告模板 |
| 审计留痕 | `audit_events`、`eval_audit_logs`（登记数据集/算法版本/触发/入库/设基线） | 已实现 | P1 证据包导出 |
| 模型通道与算法版本 | [路由中间件](../../src/taozhi/infrastructure/ai/fallback.py)、[运行时快照](../../evals/runtime_snapshot.py) | 已实现 | 通道顺序变更需重锁基线 |
| 缺陷管理 / 版本质量报告 | 台账（`evals/*/测评记录.md`，由 `evals/history_log.py` 按报告指纹去重追加）、断点续跑（`evals/rag_eval/checkpoint.py` `--checkpoint-file`/`--resume`/`--retry-failed-from` 与 `error_kind` 分类）、用例来源标记 `source=badcase` | 部分实现 | 缺陷登记与质量报告为**需求（未实现）** |
| 在线效果指标 | 无采纳/根因反馈入口 | **需求（未实现）** | 口径先定义，禁止估算 |
| 记忆与经验治理 | [记忆存储](../../src/taozhi/infrastructure/memory/store.py)（事实/规则文件存储） | 部分实现 | 回流门控、回标、分级晋级为**需求（未实现）** |

## 4. 采纳判定

| 岗位要求 | 判定 | 说明 |
| --- | --- | --- |
| 场景级评测集、Golden Case、自动回归、发版门禁 | 采纳 | 对齐评测中心 V3 与分层门禁，见第 5.1、6 节 |
| 证据包与停止条件 | 采纳（改造） | 复用现有停止原因与核验规则，统一字段见第 7 节 |
| 决策门控（降级/拦截/转人工） | 采纳（改造） | 复用领域规则与审核流程，补充门控结论留痕，见 5.3 |
| 评测与门控接入 CI/发布 | 采纳 | 见 5.4 与第 6 节 |
| 可审计决策轨迹与验收报告 | 采纳 | 轨迹与审计已具备；验收报告导出为 P1 需求 |
| 用例设计与回归、缺陷管理、版本质量报告、现场复现 | 部分采纳 | 用例/回归/复现包规范采纳；缺陷登记与质量报告为 P1 需求 |
| 合同效果指标在线测量与举证 | 部分采纳（有边界） | 只定义口径与局限；无反馈数据源时不产出数字，见第 9 节 |
| 记忆与经验治理 | 采纳为设计需求（P2） | 状态机与审计要求见 5.8 |

**明确不采纳**：另建独立规则引擎/策略引擎（复用领域规则与 [统一入口网关](../../src/taozhi/application/orchestration/entry_gateway.py)）；无人值守的自动晋级或自动放宽门禁；无业务数据源支撑的对客效果数字；把在线全量评测放进 CI。

## 5. 需求条目

### 5.1 Q1 场景级评测集与发版门禁

- **Q1-R1**：每个业务场景至少有一组可回归用例，包含期望行为、判定规则与数据来源；用例集随版本进 Git，内容变更必须升数据集版本号。
- **Q1-R2**：发版门禁分三层——CI 必过（仓库边界、语法、前端构建、离线回归、合成回放）、发布前必过（在线场景评测/分层评测）、发布后观察（在线效果指标）；任一层未过不得发布。
- **Q1-R3**：每个评测批次必须绑定数据集版本、算法版本与基线批次；不可比批次（版本或口径不同）不得作为放行依据。
- **验收**：`make evals-center-check` 通过；批次详情可见数据集版本/算法版本/基线标记；发布记录引用批次编号。
- **状态**：R1、R3 已实现；R2 的在线层靠受控评测任务执行与人工确认，举证模板为 P1 需求。

### 5.2 Q2 证据包与停止条件

- **Q2-R1**：结论必须带证据包，字段固定：`dataset_version`、`algorithm_version`、`git_sha`、`mode`、`scope`、`stop_reason`、`rule_results`、`citations`、`human_confirmations`、`trace_id`、`run_id`。
- **Q2-R2**：证据不足必须返回明确的缺口说明与补证路径，不允许以空结果或猜测替代。
- **Q2-R3**：停止条件必须显式记录原因（`completed`/`cancelled`/`timeout`/`max_turns`/证据不足/越权拦截），不得以静默结束代替。
- **验收**：运行轨迹可查到上述字段；抽查结论与引用一致；`make test` 中引用与缺口相关用例通过。
- **状态**：停止原因与核验已实现；证据包统一导出为 P1 需求。

### 5.3 Q3 决策门控

- **Q3-R1 超适用域降级**：问题超出资料适用域时先降级（限定范围、标注不确定、给出所需凭据），不得强行给出确定结论。
- **Q3-R2 证据缺失拦截**：无授权证据或证据不足时拦截结论，输出缺口与补证方向。
- **Q3-R3 风险分级转人工**：涉及高等级权限、越权工具、关键业务结论时进入审核并留痕；审核结论可追溯。
- **验收**：样例问题中越界类必须降级/拦截；高风险动作出现在审核队列；轨迹包含门控结论与处理人。
- **状态**：领域规则与审核流程已实现；门控结论统一字段与风险等级口径为 P1 需求。

### 5.4 Q4 接入 CI 与发布流程

- **Q4-R1**：CI 只跑确定性与离线门禁（当前为仓库边界、Python 语法、前端构建、离线回归、合成轨迹回放）。
- **Q4-R2**：在线场景评测必须通过受控评测任务（`POST /api/evaluations/runs/trigger`，支持 `Idempotency-Key` 请求头防重）执行，结果入库后才可作为发布依据；执行失败与门禁失败分别记录。
- **Q4-R3**：推送前本地跑第 1–4 类快检，权威判定以 GitHub CI 为准；禁止跳过钩子、强推或删测试。
- **验收**：CI 四个 job 全绿；评测任务状态可查（`GET /api/evaluations/jobs/{job_id}`）；发布记录关联批次。
- **状态**：已实现。

### 5.5 Q5 可审计决策轨迹与验收报告

- **Q5-R1**：验收报告必须由评测批次、证据包与审计记录生成，禁止手工填写指标数字。
- **Q5-R2**：报告需含批次编号、数据集/算法版本、门禁结论、失败用例清单、不可比声明与证据摘要（SHA-256）。
- **Q5-R3**：报告与原始评测报告一并留档，支持按 SHA-256 校验。
- **验收**：报告字段可回溯到库表与对象存储；抽样校验 SHA 一致。
- **状态**：轨迹/报告/审计已实现；报告模板与导出为 P1 需求。

### 5.6 Q6 测试设计、回归、缺陷与现场复现

- **Q6-R1**：用例需覆盖数据类异常：口径对齐、字段缺失、时钟/时区异常、权限/授权变更。
- **Q6-R2**：缺陷登记应包含编号、关联用例、数据集/算法版本、根因分类、修复批次与闭环状态（P1 需求）。
- **Q6-R3**：版本质量报告按发布版本汇总门禁结论、失败用例、缺陷统计与趋势（P1 需求）。
- **Q6-R4**：现场验收问题必须提供复现包：环境、数据版本、算法版本、批次/轨迹 ID、最小复现步骤、预期与实际。
- **验收**：数据类用例在回归集内；复现包模板可用；缺陷与质量报告字段清晰。
- **状态**：R1/R4 已实现（用例与台账）；R2/R3 为需求（未实现）。

### 5.7 Q7 在线效果指标与对客举证（有边界）

- **Q7-R1**：定义「建议被采纳」「根因判断正确」的判定规则与反例，明确采样框、去重规则、归因窗口与最小样本。
- **Q7-R2**：统计必须给出比率与 95% 置信区间，并声明不可外推范围与选择偏差。
- **Q7-R3**：数据源缺失时输出「不可测」，禁止用估计值、经验值或人工编造数字充当指标。
- **验收**（数据源就绪后）：反馈入口、抽样脚本、口径文档与月度报告齐备，抽查样本可回溯。
- **状态**：**需求（未实现）**；当前无采纳/根因反馈入口，只能人工抽样与台账记录。

### 5.8 Q8 记忆与经验治理（P2 设计需求）

- **Q8-R1**：Agent 结论回流入库前必须过门控：来源可追溯、证据充分、不与现有规则冲突；不满足则拒绝入库并记录原因。
- **Q8-R2**：经验条目状态机 `draft → candidate → effective → retired`，晋级需样本量阈值 + 人工确认双条件，退役保留历史。
- **Q8-R3**：定期回标只追加新版本，不改写历史条目；回标结论需可审计。
- **验收**：状态迁移有审计记录；回标历史可查；生效条目可追溯到证据与确认人。
- **状态**：记忆存储与召回已具备（事实/规则 + 关键词/置信度/时效排序 + 调研侧注入）；门控、回标、晋级与跨任务语义召回为**需求（未实现）**。

## 6. 发版质量门禁矩阵

| 层 | 检查内容 | 触发时机 | 命令/接口 | 阻塞 | 产出举证 |
| --- | --- | --- | --- | --- | --- |
| L0 仓库与规范 | 敏感信息、目录登记、全目录 `README.md`/`AGENTS.md` 门禁、零豁免文档同步、Compose 校验、大文件、提交规范 | 每次推送 | `make check-repository`、`make check-docs`、`make check-docs-diff`、`make check-compose`、`make check-commits` | 是 | CI 日志 |
| L1 语法与前端构建 | Python 编译、Ruff 规范与格式、ESLint/Prettier、TypeScript 与生产构建 | 每次推送 | `make check`、`make lint-py`、`make lint-web check-format build-web` | 是 | CI 日志、`web/dist` |
| L2 离线回归 | 权限、流程、开发门禁、评估单元测试 | 每次推送 | `make test` | 是 | 测试报告 |
| L3 合成轨迹回放 | 数据集契约校验、Agent 判定与回放（离线合成） | 每次推送 | `make evals-agent-replay`（`validate_eval_datasets.py --check`） | 是 | 校验输出 / 评测报告 JSON |
| L4 在线场景评测 | RAG 三层 / Agent 真实批次，与基线对比 | 发布前，受控触发 | `POST /api/evaluations/runs/trigger`（`Idempotency-Key`）、`make evals-center-publish` | 是（发布前） | 评测批次 + 原始报告对象（SHA-256） |
| L5 发布后观测 | 在线效果指标、失败归因、缺陷闭环 | 发布后周期 | 受控抽样与台账（数据源就绪后接入） | 否（观察项，触发阈值后升级） | 观测报告（P1/P2） |

门禁结论必须记录「层级、批次编号、数据集版本、算法版本、通过/失败、时间与执行人」，作为验收材料的一部分。

## 7. 证据包与决策轨迹

| 字段 | 来源 | 必填 | 说明 |
| --- | --- | --- | --- |
| `dataset_version` | `eval_datasets.version` | 是 | 数据集版本，内容变更必须升版本 |
| `algorithm_version` | `eval_profiles.version_tag`/`digest` | 是 | 算法版本快照（见第 8 节） |
| `git_sha` | 批次/运行时快照 | 是 | 代码提交 |
| `mode` / `scope` / `metric_schema_version` | `eval_runs` | 是 | 执行方式、覆盖范围与指标目录版本隔离 |
| `stop_reason` | 运行期停止判定 | 是 | 完成/取消/超时/轮次上限/证据不足/越权拦截 |
| `rule_results` | 判定与核验 | 是 | 约束、引用、数字核验结果 |
| `citations` | 发布结果 | 按需 | 引用文档、版本与片段 |
| `human_confirmations` | `task_reviews`/`approvals` | 按需 | 审核人、结论、时间 |
| `trace_id` / `run_id` | 轨迹与评测批次 | 是 | 可回放定位 |
| `report_sha256` | 原始报告对象 | 是 | 完整性校验 |

存储位置：元数据、独立用例（`eval_dataset_cases`）与逐例结果（含 `capability`/`difficulty`/`track`/`error_kind`/`metric_scores` 分面）在 PostgreSQL（`eval_datasets`、`eval_runs`、`eval_case_results`、`eval_baselines`），原始报告在对象存储（`eval_run_reports` 记录对象键与 SHA-256，MinIO 不可用时回退本地私有目录），轨迹在任务 Span 与诊断事件，写入审计在 `audit_events` 与 `eval_audit_logs`。

**导出要求（P1 需求）**：按批次生成验收证据包（JSON + 摘要），字段来自上述来源，生成后计算 SHA-256 并可校验；导出过程不修改原始数据。

## 8. 模型通道与算法版本口径

| 项 | 口径 |
| --- | --- |
| 首选通道 | 阿里云百炼（`BAILIAN_*`，OpenAI 兼容，DeepSeek V4.1 Flash），用于首次 API 调用 |
| 故障转移顺序 | 百炼 → 商汤海外版 → Dots → 商汤国内主 Key → 商汤国内备用 Key；未配置密钥的通道自动跳过 |
| 算法版本摘要 | `git_sha` + 模型标识 + 检索参数 + Prompt 源文件 SHA-256 + 判定器 SHA-256，同一摘要复用同一算法版本 |
| 可比条件 | 数据集版本、`scope`、`mode`、判定器版本一致 |
| 变更影响 | 通道顺序或主模型变更即产生新算法版本；V1 发布前必须用新算法版本重新建立基线，旧基线不得直接用于放行。清理批次或数据集用 `make evals-center-purge`（默认预演），评测中心说明见 [评测说明](../../evals/README.md#评测中心) |

该口径与 [路由中间件](../../src/taozhi/infrastructure/ai/fallback.py)、[运行时快照](../../evals/runtime_snapshot.py) 的实现一致，变更时须同步修订本节。

## 9. 在线效果指标口径（部分采纳，边界明确）

| 指标 | 判定规则（建议） | 反例 |
| --- | --- | --- |
| 建议被采纳率 | 业务侧对建议做出可见动作（下单/发送/采纳标记）且 7 天内未撤回，计为采纳 | 仅打开不建议、动作由其他来源触发 |
| 根因判断正确率 | 人工复核确认根因与事实一致；或线上复现验证通过 | 结论碰巧正确但依据错误 |

统计要求：按业务场景分层抽样、同一对象多轮只计一次、给出比率与 95% 置信区间、公告最小样本与不可外推范围；数据源缺失时只输出「不可测」。

**当前边界**：产品暂无采纳/根因反馈入口，也没有客户侧回填数据；本指标只能作为 P2 需求定义，不能对外出具数字。

## 10. 测试、缺陷与现场复现

- 数据类用例：口径对齐（含单位/时区）、字段缺失、时钟异常（未来时间/时钟回拨）、权限变更（撤权/过期授权）；用例集随数据集版本进 Git，Golden Case 变更需评估基线可比性。
- 回归执行：日常走 CI 层与离线回归；发布前走在线场景评测；缺陷修复必须补回归用例（P1 需求落地字段）。
- 缺陷登记（P1 需求）：编号、标题、关联用例、数据集/算法版本、根因分类、修复批次、状态与闭环时限。
- 版本质量报告（P1 需求）：发布版本、门禁结论、失败用例与缺陷统计、对比上一版本趋势；数据来源仅限批次、证据包与审计。
- 现场复现包：环境（版本与配置项名称）、数据版本、算法版本、批次/轨迹 ID、最小复现步骤、预期与实际、失败时间点。

## 11. 落地阶段

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| P0 | 本手册固化现状与门禁矩阵；百炼为首选通道并补齐就绪判定 | 已完成 |
| P1 | 证据包导出、验收报告模板、缺陷登记、版本质量报告 | 需求（未实现） |
| P2 | 在线效果采集与统计口径落地、记忆/经验治理状态机与回标晋级 | 需求（未实现） |


## 12. Prompt 与调研任务板治理

### Prompt 资产分域

| 目录 | owner | 内容 |
| --- | --- | --- |
| `src/taozhi/application/research/prompts.py` | runtime | 协调员、研究 Worker、速答、研报合成 |
| `src/taozhi/application/rag/prompts.py` | runtime | HyDE、RAG 专家、通用兜底 |
| `src/taozhi/application/orchestration/prompts.py` | runtime | 约束型离散决策 |
| `evals/prompts.py` | eval | Agent 模型盲审 |

规则：一个 Prompt 一个 ID；`PromptSpec` 携带 version、purpose、model_tier、output_schema 与 checksum；运行期与评测期物理隔离，`evals/prompts.py` 不导入 `taozhi.application.*`；禁止内联 Prompt、旧常量别名与双份模板。

改运行期 Prompt 或评测 Prompt 必须重跑对应评测；仅搬移文本时以 `tests/test_prompt_catalog.py` 冻结 checksum，算法快照记录 `prompt_catalogs`。

### 调研任务板

- 表：`research_tasks`、`research_task_deps`、`research_task_comments`（迁移 `027_research_task_board`）。
- 状态：`ready → running → done / failed / blocked / cancelled`；所有更新由仓储 CAS revision 保护。
- 任务板是持久事实源；LangGraph state 只保存执行态。写库失败不派发。
- Worker 回写 `summary / evidence_ids / tool_records / gaps / elapsed`；速答与协调员工具也建任务记录。
- API：历史任务板由 `GET /api/tasks/{task_id}` 只读返回 `result.research_tasks`；新调研统一走 `/api/research/**`。

### 验证

`make check`、`make check-repository`、`make evals-tests`、`make evals-agent-replay`；任务板迁移由 `make migrate-test` 与 CI 覆盖。


## 13. 工具通道降级

- **通道顺序**：Amazon 为外部网关 → Amazon 搜索页 → DuckDuckGo → Bing；1688 为外部网关 → 本地 Playwright 采集。
- **统一执行器**：全局预算贯穿各通道，单通道超时取剩余预算与通道策略的较小值；瞬时失败按指数退避重试，连续失败达到阈值后熔断冷却，冷却结束半开探测；每通道独立并发信号量，避免慢通道拖垮工具。
- **结果语义**：多通道条目按 URL/ASIN/title 去重融合；合法空结果不会因为备用通道不可用而变成错误；只有所有通道都失败才返回错误，绝不伪造数据。
- **诊断码**：`tool.channel_blocked`、`tool.channel_rate_limited`、`tool.channel_unavailable`、`tool.channel_open`、`tool.channel_retry`；采集器缺失保留 `tool.scraper_missing`。
- **配置**：`TOOL_CHANNEL_MAX_RETRIES`、`TOOL_CHANNEL_COOLDOWN_SECONDS`、`TOOL_CHANNEL_FAILURE_THRESHOLD`、`TOOL_CHANNEL_BACKOFF_SECONDS`。
- **数据集契约**：数据集必须绑定当前 PDF 的 `source_corpus_sha256`；当前只保留 `rag_v1_20261203` / `agent_v1_20261203`，PDF 变化时重新生成第一版，不新增 v2/v3。
