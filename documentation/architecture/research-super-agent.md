# 调研 Super Agent 规格：DSH Agent Teams 形态

本文件是调研 Worker 从「固定 planner 扇出的 LangGraph 多智能体」迁移到「DSH Agent Teams 式 super agent」的唯一规格。实现必须先满足规格，再写代码；测试先于实现。

参考实现（本机 DSH 安装，只读）：`docs/subsystems/subagent.zh.md`、`packages/agent-team/README.zh.md`、`packages/tool-agent-team/README.zh.md`、`packages/subagent/tool-subagent-control/README.zh.md`。DSH 采用「一个 lead/root + subagent 树 + 持久共享任务板 + 收件箱消息 + wait/interrupt」，由模型通过工具动态编排，而不是宿主预先写死工作流。

## 1. 概念映射

| DSH Agent Teams | 本仓库调研 Host |
| --- | --- |
| Lead / root agent | 调研 Worker Run（Lead Agent Loop） |
| Subagent（spawn/fork） | 调研子智能体（独立上下文 + 有界 ReAct） |
| Subagent 树 / list_agents | Lead 可见的子智能体目录（名称、角色、状态） |
| send_message / 收件箱 | 调研消息与收件箱（`research_messages` / `research_inbox`），含中途干预与子级回报 |
| wait_agent | Lead 等待子智能体完成/下一输入（不阻塞轮询） |
| interrupt_agent | 取消子智能体或 Run（复用 Mission stop / Run cancel） |
| Team 任务板（team_task_*） | Team 任务板：`research_subtasks`（create/list/get/claim/complete/reopen） |
| Team 任务策略（依赖/文件提示/上限） | 子任务依赖、写范围提示、并发/预算上限 |
| 持久子会话 | 每个子智能体一次执行内的独立上下文；跨 Run 由 Host Thread 检查点承载 |

## 2. 职责边界

- **Lead Agent**：理解 Mission 目标与授权，创建 Team 任务、派发/等待子智能体、吸收证据、决定收敛并交付报告。Lead 不亲自调用外部检索工具（除轻量核验）——工具调用由子智能体完成，保持证据可追溯。
- **Subagent**：只拥有一个 Team 任务；在自身工具边界内执行有界 ReAct，产出证据、结论与缺口；完成时把结果写回 Team 任务板并向 Lead 回报（消息/完成通知）。不得创建新的 Mission、不得扩大授权。
- **Host**：负责 Mission/Thread/Run/收件箱/交付/验收/账本/预算与取消，不替 Lead 决定如何拆分调研；只做确定性校验与资源门禁。
- **评测 Harness**：仍调用 `execute_autonomous_agents(**kwargs)`，观测子智能体角色、工具轨迹、证据与报告，不依赖内部节点名。

## 3. Lead 工具契约（模型可见）

| 工具 | 输入 | 输出 | 规则 |
| --- | --- | --- | --- |
| `team_task_create` | title/detail/depends_on/write_scopes | task | 数量受 `max_subtasks` 限制；写范围仅提示 |
| `team_task_list` | filter/owner | tasks | 只读 |
| `team_task_update` | task_id/status/result/revision | task | 认领/完成/重新打开；CAS 防过期 |
| `spawn_subagent` | name/role/goal/tools/seed_queries/output_format/expected_evidence/task_id | name | 名称同 Lead 子级唯一；并发受 `max_parallel_subagents` 限制 |
| `send_subagent_message` | name/body/purpose | receipt | 只能发给本 Lead 的子级 |
| `list_subagents` | — | rows | 名称、角色、状态、任务 |
| `wait_subagents` | names/timeout_ms | settled | 等待完成通知或超时；不返回长正文 |
| `finalize_report` | outline/report_markdown | delivery | 仅 Lead 可调用；报告必须可追溯到证据/账本 |

Lead 决策循环：运行在 `application/agent` 的 `AgentHarness` 上，模型通过原生 function calling 选择 Team 工具（每个工具独立 JSON Schema），由 `AgentTool` 执行并把结果记入工具账本；直到 `finalize_report` 或预算耗尽/取消。策略按职责拆分：`lead_context`（上下文准备）、`lead_actions`（Team 动作）、`lead_board`（黑板与并发执行）、`lead_agent`（轮前预算与终态收敛）。预算沿用现有`ResearchBudget`（轮次、并发、单子智能体步数、总时长）。

## 4. 状态与持久化

- Team 任务板：沿用 `research_subtasks`（id、task_key、role、status、brief、result、error、write_scopes、依赖表），补齐 `owner_agent`（子智能体名）、`revision` CAS、完成回调。
- 子智能体目录：Lead 内存目录 + 完成消息（持久化在 `research_messages` / `research_subtasks.result`）；跨 Run 恢复由 Host Thread 检查点与 Team 任务板重建。
- 收件箱：Lead 读取用户追问/干预；子智能体完成/异常以消息进入 Lead 收件箱。`routed ≠ consumed ≠ completed` 语义沿用 Host 规格。
- 证据/操作账本：子智能体每次工具调用写 `research_operations`/`research_evidence`，Lead 的 `finalize_report` 只能引用账本证据。
- 暂停/取消：用户停止 → Mission stopped / Run cancelled；Lead 中断在跑子智能体；已完成的 Team 任务保留。
- 子智能体生命周期：派发即启动守护线程 `research-team-<task_id>`；`LeadBoard.close()` 先置取消信号，再按 `RESEARCH_SUBAGENT_JOIN_SECONDS`（默认 5s）有界等待；未退出数量如实上报，守护线程不阻塞进程退出；模型调用受 AI 层单次预算约束。

## 5. 执行入口与评测

当前实现状态：Lead Agent Loop、Team 任务板、子智能体派生/等待/消息/中断、
finalize_report 与速答已接线；旧 `planner.py` 与 LangGraph `Send` 扇出已删除，`graph.py` 仅保留
Lead 节点与归档节点。分节 6 的删除清单已执行完毕：旧 planner/Send、旧 orchestrator 决策 schema、
旧历史只读接口、评论/依赖表与相关测试均已删除；Lead 动作收敛为 DSH Team 原生工具，决策字段（reason/outline/invalidate_evidence_ids/working_steps）并入各工具 JSON Schema。


- 保留 `application/research/graph.execute_autonomous_agents(**kwargs)` 作为唯一执行入口与返回契约（report/evidence_pool/subagents/elapsed/trace_id/system_status/stop_reason 等）；内部改为 Lead Loop + Subagent Runtime，不再使用 LangGraph Send 扇出节点。
- 现有 `tests/test_research_*.py` 中与观测契约相关的断言（子智能体角色、工具轨迹、stage 事件、预算、steering）保持，迁移内部节点名相关断言到 Lead loop 的可观测事件。
- 评测数据集、指标、判定器、门禁不变；`evals/agent_eval/harness.py` 的调用方式不变。若观测字段变化，先更新契约测试，再评估是否按 VERSIONING 升版本。

## 6. 删除清单（迁移完成后）

- `application/research/planner.py` 中结构化派工/`orchestrator_router`/`Send` 扇出与 `_OrchestratorDecisionSchema`；
- `application/research/graph.py` 中 `subagent_worker`/`coordinator_tool`/`synthesizer` 节点与条件边（保留 archive/delivery 包装）；
- `application/research/coordinator_tool.py`（若只服务旧协调员工具调用）；
- 仅为旧节点服务的测试夹具与断言（迁移等价覆盖，不删有效行为）；
- 旧 Prompt：`research.orchestrator.decision` 若被 Lead Prompt 取代则删除并更新 Prompt 目录校验。

## 7. 验收

- Lead Loop 与 Team 工具契约测试（fake 模型/工具）；子智能体并行、wait/消息、预算、取消、steering 生效。
- `execute_autonomous_agents` 返回契约与现有评测 harness 回归全绿；`tests/test_research_*`、`evals/tests`、全量 `make test`、`make evals-agent-replay` 通过。
- 旧 planner/Send 节点与死代码删除后 grep 0 引用；门禁与度量基线更新。

## 8. 工作记忆与任务进度展示

- **结构由人定义**：`LeadTaskStepSchema`（id/title/status/notes）与
  `LeadToolArguments.working_steps`；Prompt v4 规定「2 步及以上必须填写、每轮回写、
  completed 不回退、同时最多一个 in_progress、只记录真实执行」。
- **服务端归一**：`normalize_working_steps` 去重、按配置截断
  （`research_task_max_steps`、`research_task_step_title_chars`、
  `research_task_step_notes_chars`）、保留旧 completed/in_progress、丢弃非法项并计数。
- **独立存储与抗压缩**：步骤保存在图状态 `working_memory.steps`，每轮渲染在 Lead
  Prompt 的证据块之前；上下文压缩只处理证据与工具观测，不触碰工作记忆。
- **实时展示**：`working_memory` 事件写入 `research_events`（载荷 goal/turn/steps/dropped），
  前端 `ResearchWorkingMemory.vue` 渲染任务进度树；运行中展开，完成后折叠，刷新由 SSE
  重放历史事件恢复。
- **验收**：`tests/test_working_memory.py`、`test_research_lead_team.py`、
  `test_research_domain.py` 覆盖归一、注入、事件推送与持久化；前端过 ESLint/Prettier/
  生产构建。
