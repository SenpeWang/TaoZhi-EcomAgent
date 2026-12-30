# 应用公共守卫 (`application/common`)

提供跨工作流复用的任务授权守卫、上下文传递、时间分页边界、Token 用量聚合与 Worker 运行期契约。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识应用层公共守卫与可观测性辅助包 |
| `guard.py` | 定义 `GuardStore` 端口及其配置/读取函数，用于访问当前任务、主体与来源权限 |
| `guard_context.py` | 提供 `use_guard_store` 与 `current_guard_store`，在 Worker 与工作流节点间传递守卫上下文 |
| `pagination.py` | 提供工作台时间顺序列表游标解析函数 `decode_time_cursor` |
| `task_guard.py` | 实现任务执行守卫（`authorized_running_task`、`validate_task_execution`）、Token 用量聚合与 `traced_node` 埋点包装 |
| `worker_runtime.py` | 定义 `WorkerRuntime` 最小运行期接口（含 `reclaim_stale_jobs`）及其全局装配访问入口 |
