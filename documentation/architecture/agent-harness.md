# Agent Harness 规格（SDD）

本文件是运行时 Agent 的唯一规格来源。实现参照 `pi-main/packages/agent` 的公开契约，
分为「循环内核」与「业务运行层」两部分，Agent 不直接依赖 Provider 实现。

```text
AgentHarness + LLM = Agent
Agent = turn 循环 + 消息 + AgentTool + 回合来源（stream_fn 或 responder）
```

唯一实现：

- `application/agent/contracts.py`：回合、工具、事件、结果与终止原因；
- `application/agent/loop.py`：唯一 turn 循环；
- `application/agent/harness.py`：业务运行层（`AgentHarness` 与 `ToolLedger`）；
- `application/agent/workspace.py`：Agent 隔离工作区与交付工件；
- `application/agent/session.py`：会话组合根与长效事实写入。

## 1. 公共契约

- 消息与工具类型复用 `domain/ai/types.py`（唯一一套 `Message` / `Context` / `Tool` /
  `ToolCall` / `StreamEvent` / `Usage`）。
- `AgentTool`：`spec`（`domain.ai.Tool`）+ `execute(arguments)` + `terminal`。
- `AgentEvent.type` 为受限字面量：
  `agent_start / agent_end / turn_start / turn_end / message_start / message_end /
  tool_execution_start / tool_execution_end`。
- `AgentResult`：`content`、`messages`、`events`、`stop: AgentStop`、`turns`。
- `AgentStop` 终止原因：

  | 取值 | 含义 |
  | --- | --- |
  | `STOP` | 本轮无工具调用，模型自然收敛 |
  | `TERMINAL` | 终止工具执行完毕，立即收敛 |
  | `ERROR` | 回合返回错误 |
  | `MAX_TURNS` | 轮次预算耗尽 |
  | `HALTED` | 轮前检查判定硬停止 |
  | `CANCELLED` | 外部取消信号 |
  | `TIMEOUT` | 时间预算耗尽 |
  | `FINISHED` | 业务动作已提前交付 |

- 回合来源二选一：
  - `stream_fn(model, context) -> Iterator[StreamEvent]`：原生流式 tool_calls，由 AI 层
    `Models.stream` 提供；
  - `responder(turn, context) -> AssistantMessage`：业务结构化策略，用
    `tool_call_turn(name, arguments)` 或 `text_turn(content)` 表达本轮动作。
- 扩展钩子：
  - `turn_context(turn, messages) -> Context`：逐轮构建模型上下文（压缩、工作记忆、审计）；
  - `before_turn(turn) -> AgentStop | None`：轮前预算/取消/交付检查；
  - `on_unknown_tool(call) -> str`：未注册工具的兜底处理，不中断循环。

## 2. 循环

```text
agent_start
for turn in 1..max_turns:
  turn_start
  reason = before_turn(turn)          # 可选，预算/取消/硬停止
  if reason: stop = reason; break
  context = turn_context(...)         # 可选，默认 system + messages + tools
  assistant = responder(turn, context)
  message_start / message_end
  if assistant.error: stop = ERROR; break
  if no tool_calls: stop = STOP; break
  for call in assistant.tool_calls:
    tool_execution_start
    execute -> ToolResult（异常记 is_error，不中断）
    tool_execution_end
    if tool.terminal: terminal = True
  turn_end
  if terminal: stop = TERMINAL; break
agent_end
```

约束：

- 工具异常不中断循环；记录 `ToolResult.is_error=True`。
- 达到 `max_turns` 明确结束（`stop=MAX_TURNS`）。
- 工具调用顺序执行；后续可扩展并行。
- 事件顺序固定，UI 与评测都依赖该顺序。

## 3. 业务运行层

`AgentHarness` 是所有业务 Agent 的唯一执行入口：

```text
harness = AgentHarness()
result = harness.run(tools=..., responder=..., prompt=..., max_turns=..., before_turn=...)
harness.ledger -> ToolLedger
```

- `ToolExecution`：`name / parameters / status / summary / data_count / dispatched / elapsed`；
- `ToolLedger`：`record_outcome(outcome, arguments, summary=...)`、`record(execution)`、
  `note_gap(text)`、`counts()`；
- MCP 回执统一由 `summarize_outcome` 生成一行摘要；
- 进度信标文案统一由 `application/research/progress.py` 生成；
- 证据包、审计跃迁与任务板写入统一由 `application/research/evidence.py` 构建。

## 4. 业务 Agent 复用

| 业务 Agent | 模块 | 策略 | 工具 | 预算与终止 |
| --- | --- | --- | --- | --- |
| Lead | `lead_agent.py`（策略）/ `lead_board.py`（黑板与 Team 执行）/ `lead_context.py`（上下文准备）/ `lead_actions.py`（Team 动作） | `decide` 渲染协调提示词并输出 Team 动作 | 建单/派发/等待/消息/中断/直调工具/速答/收敛/重规划 | `ResearchBudget.max_turns`；`before_turn` 执行硬停止；`finalize_report`/`quick_answer` 为终止工具 |
| 子智能体 | `subagents.py` | `_SubagentReAct.decide` 输出工具调用或交卷 | 每个受白名单约束的 MCP 工具 | `max_subagent_steps`；`before_turn` 注入 Lead 指令并检查取消/超时 |
| 速答 | `quick_answer.py` | `_QuickAnswerRun.decide` 首轮决策、次轮成文 | 每个速答授权 MCP 工具 | 固定 2 轮：决策 + 基于真实观测成文 |

## 5. 缓存前缀

- system prompt 与 tools 声明在请求 Context 的最前；
- 动态消息、时间、ID 只在后续消息；
- `Models` 负责把 system/tools 作为 leading system message 发送；
- 不把动态时间/UUID/证据写入 system；
- Provider 的 cached tokens 原样记录，未返回为 `None`。

## 6. 分层

- `domain/ai`：公共类型；
- `domain/ai/provider.py`：Provider 契约；
- `domain/research.py`：证据、审计跃迁与工具审计记录契约；
- `infrastructure/ai`：Models/Provider 适配；
- `application/agent`：Agent 契约、循环、Harness、工作区与会话；
- `application/research`：业务 Agent 策略、证据构建与进度文案；
- `interface/container.py`：唯一组合根。

## 7. 测试 seam

1. `Agent.prompt` 的事件顺序与 `AgentStop` 语义；
2. tool call → toolResult → 下一轮；
3. 工具异常降级；
4. `max_turns` 终止；
5. `responder` 策略式回合（结构化决策 → 工具 → 交卷）；
6. `terminal` 工具立即收敛、`before_turn` 原因终止、`on_unknown_tool` 兜底；
7. `ToolLedger` 账本与缺口统计；
8. 事件流与最终消息可回放。

## 8. 禁止

- 业务代码手写 turn 循环（Lead/子智能体/速答必须走 `AgentHarness`）；
- 维护第二套 Prompt/Tool 类型或第二套 Harness；
- 恢复已删除的空路由审计兼容层（`route_audit_scope`）或在工作流状态中持久化路由字段；
- Agent 感知 Provider 私有字段；
- 工具错误直接抛出到 UI。