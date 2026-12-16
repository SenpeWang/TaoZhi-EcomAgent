# 架构度量基线

采集命令：

```bash
PYTHONPATH=.:src .venv/bin/python scripts/architecture_metrics.py
```

## 2026-12-05 基线

| 指标 | 当前值 | 目标 |
| --- | --- | --- |
| application 直接导入 infrastructure | 0 | 0 |
| application `get_*_store()` 服务定位调用 | 0 | 0 |
| interface 直接导入 infrastructure（container 除外） | 0 | 0 |
| domain/interfaces 行数 | 450 | — |
| Store 绑定适配器文件数 | 0 | 0 |
| Store 绑定适配器行数 | 0 | 0 |
| 接口/适配器层总行数（严格口径） | 653 | ≤653（只降不升） |
| 评测层直连数据库访问数（evals） | 0 | 0 |
| 全仓库 Python 行数 | 60,131 | 结构性迁移单独说明，其余持续下降 |

每完成一个工作包重新采集并更新本文件；任何指标不得回退。

> 2026-12-05 TDD+SDD 冗余清理统一采集：组合根适配器（`store_bindings.py`、`worker_runtime.py`）
> 已内联到 `src/taozhi/interface/container.py`，`store_adapter_files`/`store_adapter_lines` 归零，
> `tests/test_architecture_metrics.py` 以 0 为上限守卫回流。
>
> 2026-12-05 评测层端口化：`evals/` 内联 SQL 与仓储直连（81 处）归零，55 条 SQL 原样迁入
> `infrastructure/persistence/evaluation_center_repo.py`，并挂到 evaluation store 的
> `evaluation_center` 端口；评测层直连数据库访问数以 0 为上限守卫。
>
> 2026-12-05 运维脚本端口化：`backup_database`、`manage_database`、`provision_accounts`、
> `seed_business_data`、`wait_for_startup` 的内联 DB 访问迁入 `maintenance_repo`、
> `business_data_repo`、`admin_repo`、`database` 仓储函数，脚本只保留编排与输出；
> CLI 参数、文案与退出码不变。
>
> 结构性迁移说明：全仓 Python 行数由清理前 50,426 增至 51,567（+1,141），系 SQL 从评测层与脚本
> 移入带契约文档的基础设施适配器所致；接口严格口径（653）与全部分层依赖、服务定位、适配器指标
> 未回退。
>
> 2026-12-06 调研 Host 重构：新增 `application/research/host/`（Router、Mission/Worker、Thread/Run、
> 消息收件箱、交付/检查/独立验收/操作账本）与 `infrastructure/persistence/research_host_repo.py`，
> 评测新增 Host 全链路挂架。全仓 Python 行数增至 55,112（+3,545）；接口严格口径（653）、
> 分层依赖、服务定位、Store 适配器与评测直连数据库守卫均未回退。
>
> 2026-12-06 旧 research 执行通道收口：删除 `application/research/execution.py`、`/api/tasks` 的
> research 提交通道、旧模型调用/steering 绑定；全仓 Python 行数降至 54,981，其余指标未回退。
>
> 2026-12-06 最终复核整改：补齐 Host 幂等/冲突、历史任务详情、模型调用账本与 Mission 行锁整改，
> 全仓 Python 行数 55,109；接口严格口径（653）与分层/评测直连数据库守卫未回退。

> 2026-12-06 调研 Super Agent：Worker 改为 DSH Agent Teams 式 Lead 工具循环（Team 任务板、
> 子智能体派生/等待/消息/中断、finalize_report），删除旧 `planner.py` 与 LangGraph `Send` 扇出；
> 全仓 Python 行数 55,307，接口严格口径（653）与分层/评测直连数据库守卫未回退。

> 2026-12-06 收口删除：移除旧 research 历史只读接口、旧会话/仓储函数、旧 orchestrator 决策命名、
> 子任务依赖表与对应测试；Lead 动作收敛为 DSH Team 工具。全仓 Python 行数 55,167，其余指标未回退。

> 2026-12-08 Agent Harness 核心：新增 PromptPlan、AgentHarness、McpToolRegistry 与静态前缀契约；
> 接口严格口径保持 653，分层/评测直连数据库守卫未回退。

> 2026-12-08 AI 层：新增 domain/ai 公共类型与 infrastructure/ai Models 注册表；
> 接口严格口径保持 653，分层/评测直连数据库守卫未回退。

> 2026-12-08 Provider 回退链与 RAG 网关：新增 FallbackProvider/Provider 目录，
> RAG LLMModelGateway 改用 AI Models；接口严格口径保持 653，分层守卫未回退。

> 2026-12-08 调研 Agent 收口：Lead、子智能体与速答改为复用 `application/agent` 的 `Agent` turn
> 循环（策略式 responder + AgentTool + before_turn 预算检查），删除 `domain/prompt_harness.py`、
> `application/agent/tool_registry.py` 与三处手写循环；同时删除 `ModelClient.generate` 兼容别名，
> 接口严格口径降至 650，分层/评测直连数据库守卫保持 0，全仓 Python 行数 58,411。

> 2026-12-08 Agent 架构收口：`application/agent` 拆为 contracts（契约与 AgentStop）、loop（唯一
> turn 循环）、harness（AgentHarness + ToolLedger）、workspace（隔离工作区）；Research 侧新增
> evidence（证据/审计/任务板统一构建）、progress（进度文案）并把 Lead 拆为 lead_board/lead_context/
> lead_actions/lead_agent；删除空路由审计兼容层 route_audit_scope、黑板死字段与重复的会话净化包装；
> 接口严格口径降至 645，分层/评测直连数据库守卫保持 0，全仓 Python 行数 59,694。

> 2026-12-09 原生工具调用：调研 Lead/子智能体/速答全部改用 OpenAI-compatible `tools`
> function calling（`AgentModelSession` + 逐工具 JSON Schema），删除 LeadDecisionSchema、
> SubagentStep/QuickAnswer 决策 schema 与 `_step_arguments` 参数翻译层；子智能体新增
> `submit_findings` 终止工具，删除 `compact_observations` 与决策提示词中的 schema 段落；
> 接口严格口径 652，分层/评测直连数据库守卫保持 0，全仓 Python 行数 59,347。

> 2026-12-09 注释策略收口：新增 `scripts/check_comments.py` 与 `tests/test_comment_policy.py`，
> `make check` 增加注释门禁；删除 `.env.example`、`.gitignore`、`config/test.env` 的说明注释与
> 14 个不可执行脚本的 shebang，前端仅保留 JSDoc。接口严格口径 652、分层/评测直连数据库守卫
> 保持 0，全仓 Python 行数 59,589。
