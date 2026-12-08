# Agent Harness 规格（SDD）

本文件是运行时 Agent 的唯一规格来源。唯一实现位于 `application/agent/runtime.py`，形状参照
`pi-main/packages/agent` 的公开契约；Agent 不直接依赖 Provider 实现。

```text
Agent = turn 循环 + 消息状态 + AgentTool + 回合来源（stream_fn 或 responder）
```

## 1. 公共契约

- 消息与类型：`SystemMessage / UserMessage / AssistantMessage / ToolResultMessage`、
  `Context`、`Tool`、`ToolCall`、`StreamEvent`、`Usage`，全部复用 `domain/ai/types.py`。
- `AgentTool`：`spec`（`domain.ai.Tool`）+ `execute(arguments)` + `terminal`。
- `AgentEvent`：
  - `agent_start` / `agent_end`
  - `turn_start` / `turn_end`
  - `message_start` / `message_end`
  - `tool_execution_start` / `tool_execution_end`
- `Agent.prompt(text) -> AgentResult`：结果包含 `content`、`messages`、`events`、`stop_reason`。
- 回合来源二选一：
  - `stream_fn(model, context) -> Iterator[StreamEvent]`：原生流式 tool_calls，由 AI 层
    `Models.stream` 提供；
  - `responder(turn, context) -> AssistantMessage`：业务结构化策略，用
    `tool_call_turn(name, arguments)` 或 `text_turn(content)` 表达本轮动作。
- 扩展钩子：
  - `turn_context(turn, messages) -> Context`：逐轮构建模型上下文（压缩、工作记忆、审计）；
  - `before_turn(turn) -> str | None`：轮前预算/取消/交付检查，返回原因即终止；
  - `on_unknown_tool(call) -> str`：未注册工具的兜底处理，不中断循环。

## 2. 循环

```text
agent_start
for turn in 1..max_turns:
  turn_start
  reason = before_turn(turn)          # 可选，预算/取消/硬停止
  if reason: stop_reason = reason; break
  context = turn_context(...)         # 可选，默认 system + messages + tools
  assistant = responder(turn, context)
  message_start / message_end
  if assistant.error: stop_reason = error; break
  if no tool_calls: stop_reason = stop; break
  for call in assistant.tool_calls:
    tool_execution_start
    execute -> ToolResult（异常记 is_error，不中断）
    tool_execution_end
    if tool.terminal: terminal = True
  turn_end
  if terminal: stop_reason = terminal; break
agent_end
```

约束：

- 工具异常不中断循环；记录 `ToolResult.is_error=True`。
- 达到 `max_turns` 明确结束（`stop_reason=max_turns`）。
- 本轮没有任何工具调用即自然收敛（`stop_reason=stop`）。
- 工具调用顺序执行；后续可扩展 parallel。
- 事件顺序固定，UI 与评测都依赖该顺序。

`stop_reason` 取值：`stop` / `terminal` / `error` / `max_turns`，或 `before_turn` 返回的业务原因
（如 `halted`、`finished`、`cancelled`、`timeout`）。

## 3. 缓存前缀

- system prompt 与 tools 声明在请求 Context 的最前；
- 动态消息、时间、ID 只在后续消息；
- `Models` 负责把 system/tools 作为 leading system message 发送；
- 不把动态时间/UUID/证据写入 system；
- Provider 的 cached tokens 原样记录，未返回为 `None`。

## 4. 业务 Agent 复用

Research 的三个循环全部运行在同一个 `Agent` 上，业务只提供策略：

| 业务 Agent | 回合来源 | 工具 | 循环预算与终止 |
| --- | --- | --- | --- |
| Lead（`research/lead_agent.py`） | `_LeadLoop.decide` 渲染协调提示词并输出 Team 动作 | Team 任务/派发/等待/消息/中断/直调工具/速答/收敛/重规划 | `ResearchBudget.max_turns`；`before_turn` 执行硬停止；`finalize_report`/`quick_answer` 为终止工具 |
| 子智能体（`research/subagents.py`） | `_SubagentReAct.decide` 输出工具调用或交卷 | 每个受白名单约束的 MCP 工具 | `max_subagent_steps`；`before_turn` 注入 Lead 指令并检查取消/超时 |
| 速答（`research/quick_answer.py`） | `_QuickAnswerRun.decide` 首轮决策、次轮成文 | 每个速答授权 MCP 工具 | 固定 2 轮：决策 + 基于真实观测成文 |

## 5. 分层

- `domain/ai`：公共类型；
- `domain/ai/provider.py`：Provider 契约；
- `infrastructure/ai`：Models/Provider 适配；
- `application/agent`：Agent/AgentTool/事件循环/会话与沙箱；
- `application/research`：业务 Agent 策略与工具；
- `interface/container.py`：唯一组合根。

## 6. 测试 seam

1. `Agent.prompt` 的事件顺序；
2. tool call → toolResult → 下一轮；
3. 工具异常降级；
4. `max_turns` 终止；
5. `responder` 策略式回合（结构化决策 → 工具 → 交卷）；
6. `terminal` 工具立即收敛、`before_turn` 原因终止、`on_unknown_tool` 兜底；
7. system/tools 在 Context 前部，动态内容不在 system；
8. 事件流与最终消息可回放。

## 7. 禁止

- 业务代码手写 turn 循环（Lead/子智能体/速答必须走 `Agent`）；
- 维护第二套 Prompt/Tool 类型或第二套 Harness；
- Agent 感知 Provider 私有字段；
- 工具错误直接抛出到 UI。