# 调研 Host 协作引擎 (`application/research/host`)

管理长效调研对话与任务协作链路，涵盖用户消息入口、Router 分派决策、Worker 执行、交付自检、独立验收与操作账本。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识调研 Host 子包 |
| `checks.py` | 实现交付确定性自检（`run_self_checks`）与独立模型验收（`run_independent_acceptance`） |
| `router.py` | 委托统一 `EntryGateway` 完成指代改写、任务关联与路由裁决（`decide_router_action`、`decision_from_entry_plan`） |
| `service.py` | 提供会话创建、消息投递（`submit_user_message`，支持透传预计算 `entry_plan`）、Router 运行（`run_router_run`）及 Mission/Worker 生命周期管理 |
| `worker.py` | 实现 `run_worker_run`，消费收件箱干预消息、透传 `entry_route` 运行调研图并写入交付、检查、验收与账本 |
