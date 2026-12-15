# Agent 领域契约 (`domain/agent`)

定义与运行期实现及具体模型框架解耦的 Agent 公共契约、工具执行记录与沙箱隔离协议（纯标准库实现）。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 导出 Agent 公共契约与隔离模式枚举 |
| `contracts.py` | 定义 `WorkspaceMode`、`ArtifactMetadata`、`AgentStop`、`AgentTool`、`AgentEvent`、`AgentResult`、`ToolExecution` 与回调类型 |
