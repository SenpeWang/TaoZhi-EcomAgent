# Agent 运行核基础设施 (`infrastructure/agent`)

提供统一的原生工具调用 Turn 循环、线程安全工具账本、多智能体隔离工作区与会话运行时实现，适配 `domain/interfaces/agent_runtime.py` 端口。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 Agent 运行核基础设施包（无透传 `re-export`，调用方直接导入具体子模块） |
| `harness.py` | 业务 Agent 执行挂架，提供 `ToolLedger` 工具账本与 `AgentHarness` 执行入口 |
| `loop.py` | 实现标准 `Agent` Turn 循环、原生工具并发/串行派发与终止语义 |
| `runtime.py` | 实现 `DefaultAgentRuntime` 端口适配器与组合根注入函数 `configure_default_agent_runtime` |
| `session.py` | 实现 `AgentSession`，管理单次调研工作区、长效事实存储与会话生命周期 |
| `workspace.py` | 实现 `AgentWorkspace`，管理子任务临时目录（scratch）与交付工件目录（artifacts） |
