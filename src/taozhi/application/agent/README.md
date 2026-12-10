# 智能体运行核 (`application/agent`)

提供统一的工具调用循环、工具账本、多智能体沙箱协议以及调研子任务工作区与会话管理。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 导出智能体核心上下文与工作区隔离协议 |
| `contracts.py` | 定义智能体公共契约：`AgentStop`、`AgentTool`、`AgentEvent` 与 `AgentResult` |
| `harness.py` | 业务 Agent 运行层，提供 `ToolLedger` 工具账本与 `AgentHarness` 原生工具执行入口 |
| `interfaces.py` | 定义 `AgentSessionPort` 与 `AgentSessionFactory` 会话端口及全局注册读取函数 |
| `loop.py` | 实现标准 `Agent` Turn 循环、原生工具派发与终止语义 |
| `protocol.py` | 定义多智能体沙箱隔离模式枚举 `WorkspaceMode` |
| `session.py` | 实现 `AgentSession`，管理单次调研子任务工作区、工具结果校验与事实存储 |
| `workspace.py` | 实现 `AgentWorkspace` 与 `ArtifactMetadata`，管理子任务临时文件与交付工件 |
