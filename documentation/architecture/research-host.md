# 调研 Host 规格：Router、Mission、Worker 与 Thread/Run（SDD）

本文件是调研多智能体从「单 Run Supervisor–Worker」迁移到 Orbit 式 Router/Worker 的唯一规格。实现必须先满足本规格，再写代码；测试先于实现。

## 1. 概念与命名

| 概念 | 定义 | 对应 Orbit |
| --- | --- | --- |
| Router | 会话入口调度者；只接受、派工、转交、停止、忽略输入 | Router |
| Mission | 用户一次调研请求的长期实体，持有原始授权与策略 | Task |
| Worker | Mission 的唯一长期执行身份，有持久收件箱与 Run 历史 | TaskWorker + Thread |
| Thread | 持久会话身份：`router`（每会话一个）或 `worker`（每 Mission 一个） | Thread |
| Run | 一次执行尝试（queued/submitted/running/…/interrupted） | Run + RunAdmission |
| Message | 不可变消息信封；路由与消费分离 | MessageEnvelope/Receipt |
| Inbox | Worker 的待消费消息队列（pending/claimed/injected） | PendingInbox |
| Delivery | Worker 自检后的报告/问题交付；`ready` 需自检 | TaskDelivery |
| Check | 通用检查回执（引文、数字、章节、工具轨迹、证据覆盖） | CheckReceipt |
| Acceptance | 独立验收回执，绑定报告 revision | independent acceptance |
| Operation/Evidence | 工具操作与证据账本，支持追溯与回放 | design-state ledger |
| InputDecision | Router 对输入的处理决定（accept/ignore/stop） | Eval/RouterAcceptance |

命名约束：用户级请求一律叫 Mission；子智能体任务板一律叫 Subtask（`research_subtasks`）；不得出现第二个名称。

## 2. 实体与不变量

- Mission 不可变字段：`id`、`owner/router/tenant/conversation`、`authorization`（原始消息 id 集合与 principal 版本）、`policy`（创建后改策略需新 Mission）。可变态：`status`、`mandate_scope`。
- 一 Mission 只绑定一个 Worker；Worker 归属写定后不可更改。
- 消息身份 `id = sha256(source, source_event_id, target_thread_id, event_version)`；同 id 不同内容必须拒绝。
- Router 不读证据、不总结 Worker 回复、不直接回答业务问题；Worker 不扩大授权、不改策略。
- `routed` 只代表消息已持久入队，不代表已消费，更不代表 Mission 完成。
- Mission 完成条件：存在 `ready` 交付 + 必需检查覆盖 + （policy 要求时）同一 revision 的独立验收通过。Run 成功不是完成条件。
- `completed` 只有用户自己的追问可以重开为 `active`；`stopped` 为终态，任何输入都不能重开。
- 所有用户可见报告/问题必须来自 Worker 原文，不得由 Router 或宿主改写；宿主只能注入身份与证据指针。

## 3. 状态机

Mission：`active -> completed`、`active -> stopped`、`completed -> active`（仅用户追问）。

Run：`queued -> submitted -> running -> succeeded | error | timeout | cancelled | interrupted`；`interrupted` 为历史暂停态，用户答复后在同一 Worker Thread 上新开 Run 并沿用检查点续跑；请求身份（request json）在同一 run 内不可变。

Delivery：`progress -> ready | blocked | failed`；`ready` 必须包含非空 self-check；报告 revision 变更使旧检查与验收失效。

Inbox：`pending -> claimed -> injected`；claim 与消费必须幂等，崩溃后可按 message id 恢复。

InputDecision：`accept | ignore | stop`；每个输入必须有且只有一个终态决定。

## 4. 数据表

`research_threads`、`research_missions`、`research_runs`、`research_messages`、`research_inbox`、`research_deliveries`、`research_checks`、`research_acceptances`、`research_operations`、`research_evidence`、`research_input_decisions`、`research_events`；旧表 `research_tasks` 改名为 `research_subtasks`（依赖表同步改名；评论表在 Host 上线后随旧评论通道删除）。

约束：所有表带 `tenant_id`；外键引用 `missions`/`threads`/`runs`；删除 Mission 级联删除其 Run/Message/Inbox/Delivery/Check/Acceptance/Operation/Evidence（审计需要时另存归档，不在本规格）。

## 5. 并发与事务

- 同一 Mission 串行：获取 `research_missions` 行锁（`SELECT ... FOR UPDATE`），必要时按 `thread_id` 加 advisory lock，禁止交叉顺序。
- 消息写入与 Inbox 入队同事务；Run admission 与 job outbox 同事务。
- 工具执行、模型调用期间不持锁；交付、检查、验收在一个事务内提交。
- 提交结果未知时按稳定身份重放：同 run_id/request 返回原记录；内容不同则拒绝。

## 6. 执行流程

1. 用户消息 → Router Run：Router 写入 `InputDecision`，对同一会话复用/创建 Mission，将原始消息路由到 Worker Inbox，入队 Worker Run。
2. Worker Run：claim Inbox 消息 → 注入 research graph（现有 `execute_autonomous_agents`）→ 工具操作写 Operation/Evidence → 报告/问题写 Delivery → 自检 Check → 需要时 Acceptance Run → 交付通知（原文）→ Mission completed。
3. 追问：Router 将消息路由到同一 Worker（Mission completed 时先重开为 active）；不得新建重复 Mission 代替追问。
4. 干预：用户中途输入同样进入 Inbox；Worker 在下一个安全点读取并调整计划。
5. 暂停/确认：Worker 在策略要求的确认点结束 Run 为 `interrupted` 并交付问题；用户答复作为消息路由回 Worker，新建 Run 从同一 Worker Thread 的检查点续跑，旧 Run 保留 `interrupted` 历史。
6. 停止：用户 stop → Mission `stopped`，取消 queued/running Run，关闭 Worker 线程并拒绝后续输入；已入库历史只读保留。

## 7. Router 契约

派工决定（结构化输出，语义等价于以下工具契约）：`assign_mission`、`send_to_mission_worker`、`stop_mission`、`ignore_input`、`ask_routing_question`；输入清单由宿主在决策前投影，Router 不读取 Worker 报告或证据。

规则：接收原始引用，不改写需求；目标不明确时提一个路由问题；不复述 Worker 内容；不读报告/证据；不选择研究工具；模型不可用时用确定性兜底：新问题→`assign_mission`；显式停止→`stop_mission`；对 active/completed Mission 的追问→`send_to_mission_worker`（completed 先重开）；否则 `ignore_input` 并记录原因。

## 8. Worker 与交付

- Worker Runtime 复用现有 research graph；保留 `execute_autonomous_agents(**kwargs)` 的返回契约与 stage 事件，评测仍可调用。
- 自检检查（required_checks）：`citation_grounded`、`numbers_supported`、`tool_trace_complete`、`report_sections`、`evidence_coverage`。
- `independent_acceptance=true` 时，验收由独立角色/线程执行，读报告 + 证据账本 + 检查回执；输出 pass/fail/unknown 并登记；不得复用 Worker 的自检结论。
- 交付通知与报告/问题在同一事务写 outbox；用户看到原文，不经 Router 再总结。独立验收由宿主以 `independent_acceptance` 角色串行登记回执，不共享 Worker 自检结论，也不新增长期线程。

## 9. 接口（破坏性，无别名）

`POST /api/research/conversations`；`POST /api/research/conversations/{id}/messages`；`GET /api/research/conversations[/{id}]`；`GET/POST /api/research/missions/{id}[/messages]`；`POST /api/research/missions/{id}/stop`；`GET /api/research/runs/{run_id}/events`（SSE，`Last-Event-ID`）。

Research 不再使用 `/api/tasks`；旧 `/research-tasks`、`/steer` 在收口阶段删除。

## 10. 失败与恢复

重复消息、同 id 不同内容、Router 歧义、模型/工具不可用、消息过长、Inbox 崩溃边界、Run 启动前崩溃、lease 过期、执行超时、取消、权限版本变化、跨租户、停止后追问、完成后追问、报告 revision 失效、验收并发、Kafka 关闭轮询、SSE 重连、历史回填不完整。

## 11. 评测

- 历史数据集/报告/基线冻结不改；允许修改 harness/runner/契约以覆盖 Router/Worker/Thread/Run。
- 用例内容或期望变化才新建主版本；仅接线变化不升版本；仅 track 覆盖用次版本。跨版本不得直接比较，新版本需重新建立真实基线。
- 评测只记录真实执行；不得补造分数、工具轨迹、TraceID。

## 12. 验收

- 领域状态机与 host 契约测试全绿；PostgreSQL 迁移正反通过；现有 research 测试与全量门禁不回退；无新增 skip/xfail/断言放宽。
- 旧 research 接口/表/别名/死代码在 WP5 全部删除且 `grep` 0 引用，删除后门禁再次全绿。