# AI 模型网关基础设施 (`infrastructure/ai`)

实现 OpenAI 兼容协议的模型适配器、多通道故障转移、模型注册表与墙钟超时预算控制。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识 AI 层基础设施包 |
| `catalog.py` | 根据运行配置构造默认 Provider 目录（`sensenova-6.9-flash` 默认兜底、百炼关闭思考链策略）、故障转移链（`build_default_models`）与主端点解析（`resolve_primary_endpoint`） |
| `deadline.py` | 提供单次模型调用与整次运行的墙钟超时控制（`model_run_budget`、`model_call_deadline`） |
| `fallback.py` | 实现通道级故障转移代理 `FallbackProvider`，首事件失败时自动切换备用通道 |
| `models.py` | 实现模型注册表 `Models`，提供流式 `stream` 与同步 `complete` 调用入口 |
| `openai_compatible.py` | 实现 `OpenAICompatibleProvider`，将 OpenAI Chat Completions 响应统一为 `StreamEvent`（支持透传 `extra_body`） |
| `runtime.py` | 实现 `AiModelRuntime`、`AiModelClient` 与 `AiAgentModelSession`，适配领域 `ModelRuntime` 端口与 `resolve_endpoint` |
