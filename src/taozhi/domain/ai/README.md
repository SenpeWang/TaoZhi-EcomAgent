# AI 领域契约 (`domain/ai`)

定义与具体大模型 SDK 解耦的 AI 公共数据类型、工具调用协议及 Provider 抽象接口。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 AI 层公共类型与 Provider 契约包 |
| `provider.py` | 定义模型提供方协议 `Provider` 与原生工具调用会话接口 `AgentModelSession` |
| `types.py` | 定义 `Model`、`Tool`、`ToolCall`、`Usage`、各类 `Message`、`Context` 与 `StreamEvent` 类型 |
