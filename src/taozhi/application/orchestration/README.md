# application/orchestration

跨入口统一网关与自适应控制原语。

| 文件 | 职责 |
|---|---|
| `entry_gateway.py` | 实现 L0-L3 级联统一入口网关（`EntryGatewaySchema`、`SemanticRouteIndex`、`register_semantic_anchors`、`resolve_entry`）：L0 硬规则 → L1 向量语义路由 → L2 防过度改写快模型 → L3 槽位校验 |
| `prompts.py` | 注册 `orchestration.entry_gateway` Prompt 目录 |
| `controller.py` | 提供检索改写死循环检测（`detect_rewrite_deadlock`） |
