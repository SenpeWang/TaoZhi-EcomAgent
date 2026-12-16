# TaoZhi-EcomAgent 项目运维与协作约定

本文件为跨会话核心约束。未经用户许可，严禁擅自修改本文件。

## 1. 变更确认与权限（最高优先级铁律）
- **修改与推送必须确认**：新增或修改任何代码、配置、文档（含 AGENTS.md 本身），以及推送到 GitHub，必须先向用户（Senpe）展示摘要并获得明确许可。
- **范围**：同时适用于 Windows 工作区与 WSL 项目目录覆盖的全部文件。
- **安全校验**：不能上传大模型的APIkey,如果检查到必须拒绝或者脱敏!

## 2. 路径与执行环境
- **项目路径**：`<项目根目录>`（WSL Ubuntu-24.04）。
- **执行方式**：一律通过约定的免密 SSH 通道执行命令（修改文件勿直接走 Windows UNC 避免权限拒绝）：
  `ssh <免密通道> '<cmd>'`
- **Python 环境**：embedding 等重依赖用 Conda `llm` 环境解释器；项目服务用 `.venv`。

## 3. Git 提交规范（Conventional Commits & Angular 标准）
- **遵循标准**：对齐国际主流 **Conventional Commits 1.0（Angular 规范）** 与 `@commitlint/config-conventional`，由 `web/commitlint.config.cjs` 和 `.githooks/commit-msg` 强制校验。
- **原子提交（Atomic Commits）**：一笔 Commit 只完成一个清晰独立的目标（按功能模块/配置/评测/文档合理拆分小粒度提交），避免大杂烩式捆绑提交导致 GitHub 目录历史混杂、难以精准回滚。
- **Header 结构**：`<type>(<scope>): <subject>`（≤100 字符，英文 scope/动词小写规范，subject 必须含中文且末尾无句号）。
- **限定 Type（11 类）**：`feat|fix|refactor|perf|style|docs|build|ci|test|chore|revert`。
- **Body 结构与折行**：Header 后空一行写正文，优先采用**标准 Markdown 多级列表（`- ` / `  - `）**，从 `git diff` 出发自底向上按模块/文件简述具体变更与原因（严禁“优化代码/更新”等空泛描述）；每行严格控制 **≤100 字符**，避免触犯 `commitlint` 的 `body-max-line-length` 拦截。
- **Footer 约定**：破坏性变更须在 Header 加 `!`（如 `feat(api)!: ...`）并在 Footer 添加 `BREAKING CHANGE: <影响与迁移说明>`；关联单号可用 `Refs: #...` / `Closes: #...`。

## 4. 仓库边界与零敏感外流
- **绝对禁止提交**：`.env*`（除 `.env.example`）、密钥凭据（API Key / Token / 私钥 / 数据库密码）、`docs/private/` 私有文档目录以及未在 `STRUCTURE.md` 登记的目录。
- **资料无敏感限制**：`data/` 与 `docs/` 为演示与评测内容，除 API Key 与私钥凭据外均可入库；本机运维手册、个人说明与历史归档统一存放于被忽略的 `docs/private/`；密钥由 `scripts/check_repository.py` 扫描拦截。

## 5. 门禁类型与推送纪律

- **门禁分七类，本地只跑快的四类**：
  1. 仓库边界与文档：`make check-repository`（敏感信息、未登记目录、大文件与二进制）、`make check-docs`（公开文档死链、反引号路径与已删除层禁引）、`make check-docs-working-tree` / `make check-docs-diff`（改源码未同步目录 `README.md`/`AGENTS.md` 零豁免阻断）、`make check-compose`（Compose 配置校验）
  2. 语法与规范：`make check`（Python 编译 + 注释策略 + 文档检查）、`make lint-py`（Ruff lint + format 检查）、`make lint-web check-format`（前端 ESLint/Prettier）
  3. 生产构建：`make build-web`（TypeScript 类型检查与产物构建）
  4. 配置契约：`make test` 中的纯配置断言（`tests/test_test_environment.py`、`tests/test_env_contracts.py`，秒级）
  5. 全量回归：`make test`（离线权限、流程、开发门禁与评估单元测试）
  6. 迁移与轨迹回归：`make migrate-test`、`make evals-agent-replay`
  7. 提交范围：`make check-commits`
- **权威判定在 GitHub CI**：第 5-7 类需要干净依赖、独立测试库与真实容器，统一由远端 Actions 执行；本地不复刻远端环境，不建镜像、不摆第二套变量、不搭临时工作区，第 1-4 类绿灯即可推送。
- **推送后必须跟进**：`gh run list --limit 1` 取 run id，`gh run watch <id> --exit-status` 等到变绿才算完成；失败必须贴出失败步骤与真实报错原文再修，不得重跑碰运气，也不得删测试、加 skip、改 `continue-on-error` 或关工作流让红灯变绿。
- **推送确认**：推送前向 Senpe 完整展示 commit 摘要与 SHA 哈希；严禁私自推送、绕过钩子（`--no-verify`）或强推（`--force`）。
- **远端推送通道（只用 SSH）**：WSL 直连 `github.com` 不通（`curl` 返回 FAILED），推送统一经本地代理走 SSH：在 `~/.ssh/config` 的 `Host github.com` 段配置本地代理后直接 `git push origin main`；不使用 HTTPS 令牌旁路。直连失败症状为 pack 写满 100% 后无回执、最终 `sideband packet` 断开。

## 6. 严禁硬编码与虚假伪造
- **禁止硬编码与死路径**：严禁在代码中硬编码任何主机绝对路径（如主机绝对路径）、固定条数限制或伪造参数；所有路径必须基于模块位置、标记文件（如 `STRUCTURE.md`）或环境变量动态自适应解析。
- **严禁虚假内容与无中生有**：面向用户或前端广播的任何阶段思考、状态摘要、指标数据、采集数量（如货源条数、出厂价、验真结论等），必须 100% 真实反射底层智能体与工具调用的实际运行结果；绝对禁止通过写死文案向用户播报编造的虚假数字、提前断言或伪造成功。数据为 0 或抓取失败必须如实反映并客观说明备选降级方案。
- **项目中不能硬编码,硬编码信息需要我确认**
- **配置默认值集中**：环境变量读取与默认值只写在 `src/taozhi/config.py` 的 `Settings`/`Config`；业务代码不得散落 `os.getenv` 默认值。

## 7. 测试与评测一律使用现有正式账号（不区分测试/正式）
- **没有独立测试账号**：本地演示、集成测试、评测与文档示例一律使用现有正式业务账号 `owner`（老板）、`admin`（系统管理员）、`leader`（组长）、`staff`（员工）；不得引入“测试账号/演示账号/测评账号”等第二套账号，不设置“测试账号”与“正式账号”的区分。
- **统一口令**：本地内网演示由 `ECOM_QUICK_LOGIN_PASSWORD` 统一下发（当前 `123456`），评测登录用 `ECOM_EVAL_PASSWORD` 与之对齐；未开启快捷登录的正式环境使用 `EVAL_PASSWORD`（默认 `taozhi2026eval`，≥12 位，定义于 `evals/rag_eval/run.py`），生产禁止演示弱口令。评测账号使用现有正式业务账号，数据集使用 `data/documents` 的 50 份 PDF 与稳定 `DOC_*` 编号。

## 8. 代码注释规范（仅保留 Docstring，清理冗余注释）
- **只写 Docstring**：Python 模块/类/函数与前端 TS/JS 导出的接口/函数统一只写规范 Docstring（Google Style / JSDoc），说明职责、参数与返回值。
- **删除冗余注释**：禁止编写复述代码字面含义的行内注释、已废弃的旧逻辑注释及被注释掉的死代码；审查或修改文件时，发现此类冗余注释应一并删除。
- **CI 强制拦截**：`make check` 执行 `scripts/check_comments.py`；除 docstring/JSDoc 与
  可执行脚本首行 shebang 外，`#`、`//`、`/* */`、`<!-- -->` 以及配置文件的整行注释一律失败。

## 9. 容器网络与本地代理约定（WSL Demo 部署）
- **强制使用宿主机网络**：本项目当前为 WSL2 单机 Demo/评测部署，`docker-compose.yml` 中的 `api`、`worker`、`migrate` 容器必须保持 `network_mode: host`，直接共享 WSL 宿主机网络与本地代理出口访问海外模型（禁止改回隔离 Bridge 网段导致海外通道超时）。
- **中间件本机回环绑定**：`postgres`（`15432`）、`minio`（`19000`）、`kafka`（`19092`）、`elasticsearch`（`19200`）、`embedding`（`18555`）统一仅绑定 `127.0.0.1` 供宿主机网络容器连接，不对外网暴露端口。

## 10. 单一名称原则：重构不留别名（永远严禁兼容层）

- **永远严禁兼容层与别名**：任何情况下都不得编写向后兼容层、兼容分支、别名（Alias）、透传 `re-export`、只读派生旧属性、双写字段或签名降级 `except TypeError` 回退；不允许以“过渡期”为由保留旧写法。
- **一个概念只有一个名称与唯一定义路径**：重命名字段、参数、类/函数或迁移模块路径时，必须在同一次变更中把所有业务调用点、测试与文档一次性切换至唯一规范名称与路径。
- **外部契约保持原样**：数据库列名、环境变量名、第三方接口字段属于数据源，不做改名；同一份内部数据不得以两个名称对外暴露。

## 11. 本地与远端 CI 同源

- **测试环境只有一份定义**：`config/test.env` 是唯一测试环境，`load_config()` 在 `ECOM_MODE=test` 时自动解析它；本地与远端 CI 因此取到同一份取值，禁止再把测试变量抄进 `.github/workflows/ci.yml`。
- **凭证只走宿主环境**：`config/test.env` 不含任何口令，`load_config()` 拒绝内嵌口令的测试连接串；`PGPASSWORD` 由本地 `.env` 或 CI 服务占位符注入，连接串与口令分离。
- **命令集只有一份定义**：CI 直接调用 `make check-repository / check-docs / check-docs-diff / check-compose / check / lint-py / lint-web / check-format / build-web / migrate-test / test / evals-agent-replay`，与推送前校验完全一致；新增步骤先加 Makefile 目标，不允许在 workflow 里手写等价命令。
- **测试模式固定独立库**：`config/test.env` 的 DSN 必须指向 `/ecom_test`，端口与 CI 服务映射一致（`15432`）；用例若切 production 模式必须自行注入 DSN，不得依赖宿主恰好存在某个变量。
- **推送后必须跟进结论**：推送后用 `gh run list --limit 1` 取 run id，`gh run watch <id> --exit-status` 等到变绿才算完成；失败必须贴出失败步骤与真实报错原文再修，不得重跑碰运气。
- **本地不复刻远端环境**：需要干净依赖、独立测试库或真实容器的验证一律交给 GitHub CI；本地只跑第 1-4 类快检，避免重复搭建环境拖慢节奏。
- **禁止妥协式变绿**：不得通过删测试、加 skip、改 `continue-on-error`、关闭工作流或放宽校验让红灯变绿。
- **环境文件唯一加载链**：`.env.example` 是唯一公开模板（必须覆盖 `Settings` 全部字段），
  私有 `.env` 不入库，`config/test.env` 是提交入库的免密测试环境；优先级固定为
  进程环境 > `ECOM_ENV_FILE` > 按 `ECOM_MODE` 选择的文件 > 默认值，
  测试模式不得读取开发者 `.env`。
- **环境契约由测试兜底**：新增或重命名环境变量必须同步 `.env.example`，
  否则 `tests/test_env_contracts.py` 直接失败；禁止把测试变量抄进 workflow。

## 12. 评测数据集文档路由（任何模型必须先读）

任何新增、修改、升级评测数据集的工作，执行前必须按顺序读取：

1. `evals/datasets/AGENTS.md`（数据集创建/版本升级唯一操作规范）
2. `evals/datasets/VERSIONING.md`（主版本（major）/次版本（minor）规则）
3. `evals/datasets/README.md`（当前版本矩阵与入口）
4. `evals/naming.py`（能力/子类/来源唯一登记）
5. `evals/agent_eval/AGENTS.md` 或 `evals/rag_eval/AGENTS.md`（对应体系评测约定）

硬性规则：

- **主版本（major）**才增删改用例内容；次版本（minor）只保存 `track_overrides.json`，引用 `base_version` 的主版本（major）；
- 次版本（minor）目录禁止复制用例、回放、反例等大文件；
- 每个版本必须有 `dataset.json`、`README.md`（用途、来源、track 含义、分布、变更）；
- 升级后必须更新数据集版本矩阵、中心登记，并运行对应门禁/CI；
- 不得为通过门禁修改数据、判定器或阈值，不得伪造评测结果。

## 13. 评测实验记录与算法演进发布

- 详细评测/实验记录统一写入 `docs/private/评测实验记录.md`；该目录已被 `.gitignore` 忽略，禁止提交或上传 GitHub。
- **算法迭代一改一文（强制）**：每次修改 RAG 问答或 Agent 调研核心算法（检索、重排、规划、证据打包、事实核验、工具作用域、多智能体编排、运行期干预或 Prompt 目录），必须按体系分别在 `docs/release/rag/`（命名 `YYYY-MM-DD-rag-algo-v<N>.md`）或 `docs/release/agents/`（命名 `YYYY-MM-DD-agent-algo-v<N>.md`）**新增一篇独立版本文档**（严禁覆盖历史版本），严格遵守 `docs/release/AGENTS.md` 与对应子目录 `AGENTS.md` 的格式模板，并同步登记至子目录及总索引 `docs/release/README.md`。
- 仓库内只保留公开的指标口径、当前状态摘要、版本演进记录和可复现命令；逐例结果、失败日志、Trace、Token、长表格只写私有记录。
- 每次运行 RAG/Agent 评测，必须同时更新私有记录和对应层的 `AGENTS.md` 摘要；私有记录可引用本机 `evals/reports/` 报告路径。
- 各层 `AGENTS.md` 必须写清“公开摘要 / 算法演进记录 / 私有详细记录”的分工，禁止把详细实验记录写进受版本控制的文档。

## 14. Agent 运行时经验规则

- **唯一循环**：业务 Agent（Lead、子智能体、速答）只通过 `AgentHarness` 运行原生 tool_calls；
  禁止业务代码手写 turn 循环，禁止用「prompt 内嵌 JSON Schema + `chat_json` 解析」驱动 Agent 循环。
- **工具即契约**：每个业务动作对应一个 `AgentTool`，参数用独立 JSON Schema（`spec.parameters`）
  声明；参数不合法、预算不足等以工具错误回传模型自纠，不直接抛给 UI。
- **结构化收尾**：需要结构化结果时用终止工具（如 `submit_findings`）提交，不再为收尾额外
  调用一次模型；无工具调用即终态，正文即结论。
- **账本与证据单一来源**：工具轨迹统一记入 `ToolLedger`，证据、审计与进度分别由
  `application/research/evidence.py` 与 `application/research/progress.py` 构建，禁止在节点内重复拼装。
- **已删除层不得回流**：`infrastructure/llm`、`route_audit_scope`/`llm_route_history`/
  `active_llm_endpoint`、`PromptPlan`/`McpToolRegistry`、`compact_observations` 均已移除，
  禁止以兼容层、别名或双写字段恢复。

## 15. 生产级工程与容器交付规范

- **统一以生产级标准设计与实现**：所有业务代码、数据库迁移、API 契约与部署配置必须按生产级可靠性标准开发（并发安全与行锁粒度、幂等重试、显式校验、可观测链路完整、优雅停机、秘钥与配置外部注入），禁止只在“本地能跑”前提下凑合。
- **单一应用镜像构建与上下文瘦身**：`docker-compose.yml` 仅由 `migrate` 构建 `taozhi-ecomagent/app:latest`，`api` 与 `worker` 直接复用该镜像，禁止多服务重复构建/导出；`.dockerignore` 必须排除 `tests`、`docs`、`evals/tests`、`.env*` 与私有数据，严禁将本地测试、密钥或冗余缓存打入生产镜像。
- **WSL2 单机与生产隔离双环境叠加**：`docker-compose.yml` 保持第 9 节本机 WSL2 约定；正式生产服务器必须叠加 `docker-compose.prod.yml`（`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`），切入隔离内网 `ecom-net`、关闭中间件宿主机端口与本地代理变量，仅回环暴露 API 端口给反向代理，并按需通过 `ECOM_WORKER_REPLICAS` 水平扩展 Worker。
- **运行时安全、日志与优雅停机硬约束**：生产容器统一以非 root 用户运行并开启 `init: true` 与 `security_opt: no-new-privileges:true`；全容器强制开启 `json-file` 日志轮转（`max-size: 50m`、`max-file: 5`）；`api`/`worker` 保持 `STOPSIGNAL SIGTERM` 与 `stop_grace_period: 30s`，确保停机前完成 Kafka 位点提交与 Span 刷盘；变更提交前需通过 `test_compose_startup.py`、`test_startup_gate.py`、`test_env_contracts.py` 与 `docker compose config` 校验。
