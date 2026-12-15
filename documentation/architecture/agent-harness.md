# Agent Harness 规格（SDD）

本文件是运行时 Agent 的唯一规格来源。实现参照 `pi-main/packages/agent` 的公开契约，
分为「循环内核」与「业务运行层」两部分，Agent 不直接依赖 Provider 实现。

```text
AgentHarness + LLM = Agent
Agent = turn 循环 + 消息 + AgentTool（原生 function calling）+ AgentModelSession
```

唯一实现：

- `domain/agent/contracts.py`：工具、事件、结果、工作区模式与终止原因；
- `domain/interfaces/agent_runtime.py`：`AgentRuntime`、`AgentHarnessPort`、`ToolLedgerPort`、`AgentWorkspacePort`、`AgentSessionPort` 端口；
- `infrastructure/agent/loop.py`：唯一 turn 循环；
- `infrastructure/agent/harness.py`：业务运行层（`AgentHarness` 与 `ToolLedger`）；
- `infrastructure/agent/workspace.py`：Agent 隔离工作区与交付工件；
- `infrastructure/agent/session.py`：会话管理与长效事实写入；
- `infrastructure/agent/runtime.py`：`DefaultAgentRuntime` 端口适配器；
- `domain/ai/provider.py`：`AgentModelSession` 原生工具调用会话契约。

## 1. 公共契约

- 消息与工具类型复用 `domain/ai/types.py`（唯一一套 `Message` / `Context` / `Tool` /
  `ToolCall` / `StreamEvent` / `Usage`）。
- **工具协议走原生 function calling**：`AgentTool.spec.parameters` 是该工具自己的
  JSON Schema；Provider 写入请求 `tools[].function.parameters`，并把模型的
  `tool_calls` 解析为 `ToolCall(id, name, arguments)`。工具参数由 Provider 解析为
  `dict`，业务不再做「决策字段 → 工具参数」的翻译。
- `AgentModelSession`（`domain/ai/provider.py`）：`model` + `stream(context)`，由
  `ModelRuntime.agent_client()` 打开；实现同时记录 LLM span 与 token 用量。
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

- 回合来源：原生工具调用会话 `session`；`stream` 事件中的 `tool_call` 直接执行，
  不存在「prompt 内嵌 schema + 文本解析」的第二条回合通道。
- 钩子：
  - `turn_context(turn, messages) -> Context`：逐轮构建模型上下文（压缩黑板、渲染提示词）；
  - `before_turn(turn, agent) -> AgentStop | None`：轮前预算/取消/交付检查；运行中可用
    `agent.inject(text)` 注入干预消息（Lead → 子智能体指令）；
  - `on_unknown_tool(call) -> str`：未注册工具的兜底处理，不中断循环。

## 2. 循环

```text
agent_start
for turn in 1..max_turns:
  turn_start
  reason = before_turn(turn, agent)     # 可选，预算/取消/硬停止
  if reason: stop = reason; break
  context = turn_context(...)           # 可选，默认 system + messages + tools
  assistant = aggregate(session.stream(context))
  message_start / message_end
  if assistant.error: stop = ERROR; break
  if no tool_calls: stop = STOP; break
  for call in assistant.tool_calls:
    tool_execution_start
    execute -> ToolResult（异常以错误文本回传模型，不中断）
    tool_execution_end
    if tool.terminal: terminal = True
  turn_end
  if terminal: stop = TERMINAL; break
agent_end
```

约束：

- 工具异常不中断循环；错误以 `ToolResult.is_error=True` 且携带原因回传，模型下一轮自纠。
- 达到 `max_turns` 明确结束（`stop=MAX_TURNS`）。
- 工具调用顺序执行；同一助手回合可包含多个 `tool_calls`。
- 事件顺序固定，UI 与评测都依赖该顺序。

## 3. 业务运行层

`AgentHarness` 是所有业务 Agent 的唯一执行入口：

```text
harness = AgentHarness()
result = harness.run(session=..., tools=..., prompt=..., system_prompt=...,
                     max_turns=..., turn_context=..., before_turn=..., on_unknown_tool=...)
harness.ledger -> ToolLedger
```

- `ToolExecution`：`name / parameters / status / summary / data_count / dispatched / elapsed`；
- `ToolLedger`：`record_outcome(outcome, arguments, summary=...)`、`record(execution)`、
  `note_gap(text)`、`counts()`；
- MCP 回执统一由 `summarize_outcome` 生成一行审计摘要；
- 进度信标文案统一由 `application/research/progress.py` 生成；
- 证据包、审计跃迁与任务板写入统一由 `application/research/evidence.py` 构建。

## 4. 业务 Agent 复用（原生工具）

| 业务 Agent | 工具 | 预算与终止 |
| --- | --- | --- |
| Lead（`lead_agent.py` + `lead_actions.py`） | 8 个 Team 工具：`team_task_create`/`spawn_subagent`/`wait_subagents`/`send_subagent_message`/`interrupt_agent`/`call_tool`/`quick_answer`/`finalize_report`，每个工具独立 JSON Schema（`LeadToolArguments` 公共字段：`reason`/`outline`/`invalidate_evidence_ids`/`working_steps`） | `ResearchBudget.max_turns`；`before_turn` 执行硬停止；`finalize_report`/`quick_answer` 为终止工具；预算越界由工具返回错误文本，模型下一轮自纠 |
| 子智能体（`subagents.py`） | 每个白名单 MCP 工具 + `submit_findings`（闭合 schema，终止工具） | `max_subagent_steps`；`before_turn` 注入 Lead 指令并检查取消/超时；未交卷时按账本确定性收敛 |
| 速答（`quick_answer.py`） | 每个速答授权 MCP 工具 | 固定 2 轮：工具回合 + 基于真实观测成文；不满足速答条件由 Lead 工具守卫返回错误 |

观测与上下文：

- 子智能体不再手工渲染「观测 JSON」，工具结果以原生 `tool` 消息回给模型，单条预览受
  `settings.context_observation_preview_chars` 约束；
- Lead 每轮仍对黑板证据做压缩后渲染上下文（`turn_context`），并附「上一动作结果」；
- 已删除的 `compact_observations` 不再使用：原生消息历史取代自建观测压缩。

## 5. 缓存前缀

- system prompt 与 tools 声明在请求 Context 的最前；
- 动态消息、时间、ID 只在后续消息；
- `Models` 负责把 system/tools 作为 leading system message 发送；
- 不把动态时间/UUID/证据写入 system；
- Provider 的 cached tokens 原样记录，未返回为 `None`。

## 6. 分层

- `domain/ai`：公共类型与 Provider/AgentModelSession 契约；
- `domain/research.py`：证据、审计跃迁与工具审计记录契约；
- `infrastructure/ai`：Models/Provider/原生会话适配；
- `domain/agent` 与 `domain/interfaces/agent_runtime.py`：Agent 契约与运行核端口；
- `infrastructure/agent`：Agent 循环、Harness、工作区、会话与 `DefaultAgentRuntime`；
- `application/research`：业务 Agent 策略、工具 Schema、证据与进度构建；
- `interface/container.py`：唯一组合根。

## 7. 测试 seam

1. `Agent.prompt` 的事件顺序与 `AgentStop` 语义；
2. tool call → toolResult → 下一轮（原生会话脚本）；
3. 工具异常以错误文本回传且不中断；
4. `max_turns` 终止；
5. `terminal` 工具立即收敛、`before_turn` 原因终止、`on_unknown_tool` 兜底；
6. `ToolLedger` 账本与缺口统计；
7. 事件流与最终消息可回放。

## 8. 禁止

- 用「prompt 内嵌 JSON Schema + `chat_json` 解析」驱动 Agent 循环；
- 业务代码手写 turn 循环（Lead/子智能体/速答必须走 `AgentHarness`）；
- 维护第二套 Prompt/Tool 类型或第二套 Harness；
- 恢复已删除的空路由审计兼容层（`route_audit_scope`）或在工作流状态中持久化路由字段；
- 工具错误直接抛出到 UI（必须作为工具结果回传模型自纠）。