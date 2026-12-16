# AI 层规格（SDD）

本文件是底层模型 API 的唯一规格来源。实现参照 `pi-main/packages/ai` 的分层与公开接口形状，不复制其 TypeScript 实现。

## 1. 职责

AI 层只负责模型访问：

- Provider 注册与模型目录；
- 认证解析；
- 统一 `stream` / `complete`；
- 事件流、usage 与成本；
- Provider 故障转移与超时/取消；
- 把 Provider 私有字段归一为公共类型。

AI 层不负责：

- Agent 循环、工具执行、消息队列；
- Prompt 业务策略、记忆、检索、权限；
- 数据库、HTTP 路由。

## 2. 公共类型

```text
Model(id, name, provider, api, base_url, context_window, max_tokens, reasoning, cost)
Provider(id, models(), stream(model, context, options))
Models.register(provider); get_model(provider, id); stream(model, context); complete(model, context)
Context(system_prompt, messages, tools)
Message = SystemMessage | UserMessage | AssistantMessage | ToolResultMessage
Tool(name, description, parameters, output_schema)
ToolCall(id, name, arguments)
Usage(input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, total_tokens, cost)
StreamEvent(type, delta, tool_call, usage, error)
StopReason = stop | length | tool_calls | error | aborted
```

## 3. 不变量

1. `stream()` 不抛请求异常；错误编码为 `error` 事件，并以 `stop_reason=error` 结束。
2. `complete()` 消费事件后返回完整 `AssistantMessage`，包含文本、tool calls、stop reason 与 usage。
3. `Tool.parameters` 是 JSON Schema；工具参数在 Agent 层校验，不在 Provider 内做业务校验。
4. 认证只从环境/凭据存储解析，禁止把 key 写入日志、Prompt 或报告。
5. `usage.cache_read_tokens` 只能来自 Provider 原始字段；缺失为 `None`，不得伪造 0。
6. Provider 不感知业务；新增 Provider 只加适配器，不改 Agent/RAG。
7. 单次 `stream` / `complete` 受墙钟预算约束（`LLM_CALL_BUDGET_SECONDS`，默认 150s）：预算耗尽以 `error` + `done` 结束，并关闭底层事件流。
8. Provider 网络超时取「通道超时」与「调用预算」的较小值；供应商 SDK 重试关闭（`max_retries=0`），通道切换只由 `FallbackProvider` 负责。

## 4. 缓存与顺序

- Provider 请求的 `Context` 中，system prompt 与工具声明必须在消息序列最前；
- `session_id`、`cache_retention` 原样传给支持缓存的 Provider；
- 动态用户内容、时间、ID 只能出现在后续消息；
- provider 返回 cached tokens 时记录，未返回时记录 `None`。

## 5. 故障转移

- Provider 选择、熔断、超时、重试集中在 `infrastructure/ai/fallback`；
- Agent/RAG 只接收统一事件与错误；
- 不允许在各业务模块重复实现通道选择。
- `FallbackProvider` 以 `LLM_CALL_BUDGET_SECONDS` 作为单次调用墙钟预算，并叠加 `infrastructure/ai/deadline` 的运行剩余预算；
- 预算耗尽时不再切换新通道，直接输出 `error` + `done`。

## 6. 测试 seam

1. `Models.register/get_model/stream/complete`；
2. FakeProvider 的事件顺序与 usage；
3. OpenAI-compatible 适配器的文本、toolCall、error、abort；
4. fallback 顺序与中止；
5. cached tokens 的解析与空值语义。

## 7. 迁移

旧 `infrastructure/llm` 已删除；模型调用统一走 `infrastructure/ai`，不保留兼容别名。