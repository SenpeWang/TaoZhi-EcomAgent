# 记忆存储适配器 (`infrastructure/memory`)

提供多租户长期记忆文件存储、来源追踪服务及领域会话记忆接口适配。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识多租户长效记忆库与上下文检索辅助包 |
| `interfaces.py` | 实现 `MemoryAdapter` 并提供 `configure_default_conversation_memory` 装配入口 |
| `service.py` | 管理多租户记忆实例缓存与追问上下文读取（`get_memory_store`、`get_followup_context`） |
| `store.py` | 实现 `LongTermMemoryStore`，以文件锁串行化持久化按租户隔离的长期事实与规则 |
