# application/orchestration

跨入口统一网关与自适应控制原语。

| 文件 | 职责 |
|---|---|
| `entry_gateway.py` | 实现统一入口网关（`EntryGatewaySchema`、`EntryRequest`、`resolve_entry`）：单次快模型完成指代改写、实体过滤抽取、路由收敛与校验，涉密/禁外发零外部调用 |
| `prompts.py` | 注册 `orchestration.entry_gateway` Prompt 目录 |
| `controller.py` | 提供检索改写死循环检测（`detect_rewrite_deadlock`） |
