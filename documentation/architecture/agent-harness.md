# Agent Harness 规格（SDD）

本文件是运行时 Agent 的唯一规格来源。实现参照 `pi-main/packages/agent` 的公开形状；Agent 不直接依赖 Provider 实现。

```text
Agent = 事件循环 + 消息状态 + AgentTool + Provider StreamFn
```

## 1. 公共契约

- `AgentMessage`：System/User/Assistant/ToolResult。
- `AgentContext`：system prompt + messages + tools。
- `AgentTool`：`spec`（Tool JSON Schema）+ `execute(arguments)`。
- `AgentEvent`：
  - `agent_start` / `agent_end`
  - `turn_start` / `turn_end`
  - `message_start` / `message_end`
  - `tool_execution_start` / `tool_execution_end`
- `Agent.prompt(text) -> AgentResult`：结果包含 content、messages、events。
- `stream_fn(model, context) -> Iterator[StreamEvent]`：由 AI 层 `Models.stream` 提供。

## 2. 循环

```text
agent_start
loop:
  turn_start
  context = system + messages + tools
  assistant = aggregate(stream_fn(model, context))
  message_start/end
  if assistant has tool calls:
    for call:
      tool_execution_start
      execute / error -> ToolResult
      tool_execution_end
    turn_end
    continue
  turn_end
  break
agent_end
```

约束：

- 工具异常不中断循环；记录 `ToolResult.is_error=True`。
- 达到 `max_turns` 明确结束。
- 工具调用顺序执行；后续可扩展 parallel。
- 事件顺序固定，UI 与评测都依赖该顺序。

## 3. 缓存前缀

- system prompt 与 tools 声明在请求 Context 的最前；
- 动态消息、时间、ID 只在后续消息；
- `Models` 负责把 system/tools 作为 leading system message 发送；
- 不把动态时间/UUID/证据写入 system；
- Provider 的 cached tokens 原样记录，未返回为 `None`。

## 4. 分层

- `domain/ai`：公共类型；
- `domain/ai/provider.py`：Provider 契约；
- `infrastructure/ai`：Models/Provider 适配；
- `application/agent`：Agent/AgentTool/事件循环；
- `application/research`：业务 Agent 策略与工具；
- `interface/container.py`：唯一组合根。

## 5. 测试 seam

1. `Agent.prompt` 的事件顺序；
2. tool call → toolResult → 下一轮；
3. 工具异常降级；
4. `max_turns` 终止；
5. system/tools 在 Context 前部，动态内容不在 system；
6. 事件流与最终消息可回放。

## 6. 禁止

- 业务代码手写 turn 循环；
- Agent 感知 Provider 私有字段；
- 双套 Prompt 拼接或旧 Harness 并存；
- 工具错误直接抛出到 UI。