# 通用编排控制 (`application/orchestration`)

提供无状态的离散路由决策引擎、防死锁控制器及通用编排 Prompt 目录。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 导出离散决策引擎与确定性控制器 |
| `controller.py` | 实现确定性控制守护器 `DeterministicController`，检测问题改写死锁 |
| `decision.py` | 实现离散决策与意图路由引擎（`DecisionEngine`、`DecisionPath`、`ChoiceResult`） |
| `prompts.py` | 定义通用编排决策使用的 Prompt 模板目录 |
