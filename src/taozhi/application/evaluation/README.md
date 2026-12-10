# 评测执行与快照 (`application/evaluation`)

负责在 Worker 进程内执行真实评测运行器、回传进度、支持取消入库，并为评测运行固化不可变数据集内容快照。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识评测任务执行与快照包 |
| `dataset_snapshots.py` | 固化不可变数据集套件用例（`eval_dataset_cases` 映射）与文件摘要，提供 `ensure_snapshot`、`validate_report_cases` 与 `backfill_snapshots` |
| `execution.py` | 实现 Worker 内评测任务调度、进度监听、中断取消、报告校验绑定与入库入档 |
