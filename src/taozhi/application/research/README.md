# 市场调研多智能体 (`application/research`)

实现市场调研的自治多智能体 LangGraph 编排、Lead Team 调度、专职子智能体 ReAct 执行、证据黑板及长效 Host 协作。

| 目录 / 文件 | 职责 |
| --- | --- |
| `host/` | 调研 Host 子包：Router 调度、Mission/Worker 生命周期、收件箱、交付检查与独立验收 |
| `__init__.py` | 标识市场调研自治多智能体编排包 |
| `collaboration.py` | 实现线程安全多智能体协同总线 `MissionBus`（`AgentMessage` 邮箱、共享工作区、联动取消与工具缓存；导出 `LinkedCancelEvent`、`MissionBus`） |
| `coordinator_tool.py` | 实现协调员直接工具节点 `coordinator_tool_node`，执行轻量核验并将 `unknown` 纳入非成功回执回写黑板 |
| `evidence.py` | 统一构建调研证据、工具审计跃迁与 Team 任务板结果（导出 `active_evidence`、`build_evidence`、`build_transition`、`publish_board`） |
| `graph.py` | 组装并执行市场调研 LangGraph 编排图（`build_autonomous_agent_graph`、`execute_autonomous_agents`，透传 `entry_route` 并按可选 `principal` 绑定 `use_tool_principal`） |
| `hooks.py` | 提供运行时回调注册表 `RuntimeHooks`、进度推送及 Steering 增量收集助手 |
| `lead_actions.py` | 定义 Lead 的原生 Team 工具动作集合 `TeamActions` 及其 JSON Schema 规约（收敛前先检查并吸收新到运行期干预 `collect_board_steering`；导出 `TeamActions`、`run_synthesizer`、`specs_from_decision`） |
| `lead_agent.py` | 实现调研 Lead Agent 原生工具调用循环（`lead_agent_node`、`_LeadLoop`；`entry_route == "quick_answer"` 首轮无证据无干预时直通 `quick_answer_worker_node`） |
| `lead_board.py` | 管理 Lead 黑板状态 `LeadBoard`、证据、Team 任务与在跑子智能体预算 |
| `lead_context.py` | 通过统一 `MemorySystem` 门面准备 Lead 每轮决策上下文 `LeadTurn`：运行期干预吸收 `collect_board_steering`、证据压缩、工作记忆与提示渲染 |
| `orchestration.py` | 提供 Lead 编排辅助：任务规约序列化、兜底任务与提示词渲染 |
| `progress.py` | 统一调研 Agent 启动、结束与工具调用进度信标文案 |
| `prompts.py` | 定义调研智能体 v5 运行期 Prompt 模板目录（含单文档轻量派发、精确 `query`/`limit` 原样复刻、逐字条款引用与运行期干预显式落地规范；已移除退役的 `research.router.dispatch`） |
| `quick_answer.py` | 实现速答 Worker 节点 `quick_answer_worker_node`，最多执行一次原生工具调用 |
| `reporter.py` | 实现终审研报合成节点 `synthesizer_node` 与长效知识归档 `archive_research` |
| `schemas.py` | 定义市场调研多智能体结构化输出 Schema 与 Lead 工具参数契约 |
| `strategies.py` | 提供调研默认可插拔策略实现：`BudgetResearchContextCompressor`（上下文预算压缩）、`DefaultEvidenceProjector`（证据与审计投影）、`StructuredReportSynthesizer`（结构化研报合成）与 `replay_step_artifacts`（离线步骤工件确定性重放验证） |
| `subagents.py` | 实现专职子智能体 ReAct 节点 `subagent_worker_node`，按工具作用域接入 Agent Harness 工具账本，支持 `context_brief` 压缩简报注入与 `StepArtifact` 持久化/幂等断点复用 |
| `task_board.py` | 提供调研任务板应用服务 `TaskBoard` 及上下文绑定工具，同步持久化子任务状态与已完成步骤工件查询（`find_completed_artifact`） |

> 算法迭代约定：每次修改本目录调研调度、子智能体协作或提示词策略，必须在 [Agent 算法演进发布目录](../../../../docs/release/agents/README.md) 新增一篇独立版本文档（格式遵守 [agents/AGENTS.md](../../../../docs/release/agents/AGENTS.md)），不得覆盖旧版本记录。
