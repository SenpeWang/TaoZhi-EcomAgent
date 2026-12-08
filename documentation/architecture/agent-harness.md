# Agent Harness 规格（SDD）

本文件是运行时 Agent Harness 的唯一规格来源。实现必须先满足本规格，再写测试与代码；禁止在业务调用点手工拼接 Prompt 或手写独立 Agent 循环。

## 1. 定义

```text
Agent = AgentHarness + LLM + Tools + AgentSpec
```

- **AgentHarness**：唯一运行时循环，负责 Prompt、模型调用、工具调用、状态推进、预算、取消与观测。
- **LLM**：无状态模型通道，只负责生成；由 `ModelClient` 端口提供。
- **Tools**：受控工具集合，由 `ToolRegistry` 端口提供；MCP 只是其中一种适配器。
- **AgentSpec**：业务策略，提供 PromptPlan、动作解析与终止条件，不直接调用模型或工具。

## 2. 职责边界

Harness 负责：

- 构造每步 `PromptPlan`；
- 调用模型并把结构化输出解析为 `AgentAction`；
- 执行 `CallTool`，把结果写回 `AgentState`；
- 执行预算、取消、错误与停止判定；
- 记录每一步的观测与缓存前缀摘要。

Harness 不负责：

- 业务规则、权限判定、检索/排序、数据库、MCP 协议细节；
- 具体 Agent 的 Prompt 文案、工具白名单与最终交付格式；
- 把模型自由文本直接当事实。

## 3. 公共契约

### PromptPlan

```text
PromptPlan
  system: 静态 System Prompt（角色、不可变规则）
  tools:  按 name 排序的 ToolSpec 元组
  schema: 结构化输出 schema / JSON 规则（静态）
  user:   动态上下文（问题、任务、记忆、证据、观测、时间、ID、重试反馈）
  prefix_sha256: sha256(system + canonical_tools + schema)
```

顺序固定为：

```text
System -> Tools Definition -> Output Schema -> User
```

System 前缀禁止出现动态时间、UUID、query、evidence、observations、remaining_*。

### AgentAction

只允许两种动作：

- `CallTool(name, arguments)`
- `Finish(output)`

业务动作（派生子智能体、写 Team 任务板等）必须包装成 Tool，不得让 Harness 感知业务动作枚举。

### AgentState

- `step`：当前步数；
- `observations`：每步 tool 结果与状态；
- `output`：最终交付；
- `stop_reason`：结束原因。

### AgentResult

- `status`: `finished | budget_exhausted | cancelled | failed`
- `output`
- `state`
- `stop_reason`

### ToolRegistry

```text
specs() -> tuple[ToolSpec, ...]      # 稳定、已排序
call(name, arguments, *, remaining_seconds, cancel_event) -> ToolOutcome
```

工具错误必须转成带 `status` 的 observation，不直接抛到 Harness 外。

## 4. 循环契约

```text
state = initial
loop:
  if cancelled -> cancelled
  if step >= max_steps or wall-clock exceeded -> budget_exhausted
  plan = spec.prompt(state)
  result = model.generate(plan)
  action = spec.parse(result, state)
  if action is Finish -> finished
  observation = tools.call(action)
  state = spec.reduce(state, action, observation)
```

- 模型非法输出：按规格重试或返回 `failed`，不得静默 finish。
- 工具异常：记录 observation status=error，继续循环。
- 预算/取消：立即停止，返回明确原因。
- 每一步必须记录 step span、prefix hash、tool 数量、cached tokens（若有）。

## 5. 缓存不变量

- 同一 AgentSpec / scope / schema 下，静态前缀逐字节一致；
- 工具按 name 排序，JSON 用 `sort_keys=True, separators=(",", ":")`；
- 动态时间、任务 ID、UUID、观测、重试输出只允许在 user 尾部；
- 不把 `CLAUDE.md` 或完整 `AGENTS.md` 注入 Prompt；项目当前没有 `CLAUDE.md`，不得伪造；
- provider 未返回 cached tokens 时记录 `None`，不得伪造命中率。

## 6. 测试 seam（TDD 只测这些）

1. `build_prompt_plan`：静态前缀稳定、工具排序、canonical JSON、prefix hash。
2. `AgentHarness.run`：单工具 + finish、工具错误降级、非法输出、预算、取消。
3. `ToolRegistry`：specs 稳定、call 返回结构化 outcome。
4. `LLMClient`：PromptPlan -> messages 顺序，schema 在静态前缀，重试反馈只追加尾部。
5. 迁移后的业务节点：现有行为回归测试；不测试 Harness 私有实现。

## 7. 迁移顺序

1. 核心 PromptPlan + Harness + fake ports 测试；
2. Research Subagent（ReAct 循环）；
3. Quick Answer / RAG Specialist（单轮或少量工具）；
4. Lead / Supervisor（业务动作包装成 Tool，风险最高，单独提交）；
5. 删除旧 Prompt 拼接与手写循环，补充缓存观测。

## 8. 不变式

- 不保留旧 Prompt 拼接路径或旧循环别名；
- 不改变判定器、阈值、数据口径；
- 所有行为变更必须由测试证明；
- 真实缓存命中只能来自 provider usage，不得推算或伪造。