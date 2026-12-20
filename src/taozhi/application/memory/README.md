# 分层记忆管理 (`application/memory`)

管理智能体运行期间的工作记忆、短期上下文窗口渲染、超预算证据压缩与长期记忆召回。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识记忆分层管理包 |
| `compression.py` | 实现确定性证据归并、可选模型摘要与引用保留的上下文压缩（`compact_evidence`、`CompactionResult`） |
| `context.py` | 实现短期上下文窗口 `ContextWindow`、Token 计量与预算构造（`token_profile`、`context_budget`） |
| `recall.py` | 通过领域记忆端口召回长期事实与会话摘要并完成文本渲染（`recall_long_term`、`render_digest`） |
| `system.py` | 记忆大类默认门面实现 `DefaultMemorySystem` 与组合根装配入口 `configure_default_memory_system` |
| `working.py` | 实现调研任务工作记忆 `WorkingMemory`，维护目标、步骤进度、计划、决策与证据索引 |
