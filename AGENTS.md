# TaoZhi-EcomAgent 协作与运维约定

> 本文件仅保留自动化门禁无法捕获的权限、运维与架构判断。提交格式、仓库边界、注释策略、环境契约、容器加固与分层守卫由 `Makefile` 与测试强制执行，不在此复述。

## 1. 变更确认与权限（最高优先级铁律）

- 新增或修改任何代码、配置、文档（含本文件），以及推送到 GitHub 前，必须先向 Senpe 展示变更摘要（推送须附 commit 摘要与 SHA）并获得明确许可。
- 严禁上传任何大模型 API Key、私钥或凭据；检出必须拒绝或脱敏。

## 2. 执行环境

- 项目位于 WSL Ubuntu-24.04；跨宿主操作统一通过约定的免密 SSH 通道执行，避免走 Windows UNC 路径触发权限错误。
- 重依赖（如 embedding）使用 Conda `llm` 解释器，项目服务与离线单测使用 `.venv`。

## 3. 提交、推送与 CI 纪律

- 保持原子提交（Atomic Commits）：每笔 commit 只完成一个独立目标；正文基于 `git diff` 写清模块改动与原因，拒绝空泛描述。
- 本地只跑快检（仓库/文档/Compose、语法与 lint、前端构建、配置契约），不在本地复刻远端依赖或独立库；全量回归、迁移与回放交由 GitHub CI 权威判定。
- 推送统一经 `~/.ssh/config` 走默认镜像网络直连 GitHub SSH，不使用旧 `7890` 代理或 HTTPS 令牌旁路；严禁 `--no-verify` 或 `--force`。
- 推送后必须用 `gh run list --limit 1` 与 `gh run watch <id> --exit-status` 跟进至绿灯；失败必须贴出失败步骤与真实报错原文再修，严禁重跑碰运气或通过删测试、加 skip、改 `continue-on-error` 妥协变绿。

## 4. 反虚假与禁硬编码

- 面向用户或前端广播的阶段思考、状态摘要、指标数据与采集数量，必须 100% 真实反映底层调用结果；数据为 0 或失败须如实呈现并说明降级方案，严禁编造数字或提前断言成功。
- 严禁硬编码主机绝对路径、固定条数限制或伪造参数；任何确需硬编码的值必须先经 Senpe 确认。

## 5. 正式账号策略

- 本地演示、集成测试、评测与文档示例统一使用正式业务账号 `owner`、`admin`、`leader`、`staff`，不设独立“测试/演示账号”。
- 评测口令通过 `ECOM_EVAL_PASSWORD` / `EVAL_PASSWORD` 注入（生产禁用弱口令）。

## 6. 单一名称原则（严禁兼容层）

- 严禁以“过渡期”为由编写兼容层、兼容分支、别名、透传 re-export、只读派生旧属性、双写字段或 `except TypeError` 签名降级。
- 重命名字段、符号或迁移路径时，在同一次变更中将业务调用点、测试与文档一次性切换至唯一规范名称（数据库列名、环境变量名、第三方接口字段等外部契约保持原样）。

## 7. Agent 运行时判断

- 业务 Agent（Lead、子智能体、速答）统一通过 `AgentHarness` 原生 `tool_calls` 运行，禁止手写 turn 循环或用“prompt 内嵌 JSON Schema + `chat_json`”驱动循环。
- 参数不合法、预算不足等以工具错误回传模型自纠，不直接抛给 UI；结构化收尾使用终止工具（如 `submit_findings`），无工具调用即终态。
- 工具轨迹统一记入 `ToolLedger`，证据与进度分别由 `src/taozhi/application/research/evidence.py` 与 `src/taozhi/application/research/progress.py` 单一构建，不在节点内重复拼装。

## 8. 按需文档路由

- **评测与数据集**：新增、修改或升级数据集前，先读 `evals/datasets/AGENTS.md`、`evals/datasets/VERSIONING.md`、`evals/datasets/README.md`、`evals/naming.py` 及对应体系 `AGENTS.md`（[evals/AGENTS.md](evals/AGENTS.md)）。
- **算法演进与实验记录**：修改 RAG 或 Agent 核心算法后，按 [docs/release/AGENTS.md](docs/release/AGENTS.md) 新增独立版本发布文档（严禁覆盖历史版本）；逐例明细、失败日志与 Trace 统一记入被忽略的 `docs/private/评测实验记录.md`，不入公开仓库。
