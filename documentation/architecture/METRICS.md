# 架构度量基线

采集命令：

```bash
PYTHONPATH=.:src .venv/bin/python scripts/architecture_metrics.py
```

## 2026-12-04 基线

| 指标 | 当前值 | 目标 |
| --- | --- | --- |
| application 直接导入 ai/core/infrastructure | 0 | 0 |
| application `get_*_store()` 服务定位调用 | 0 | 0 |
| interface 直接导入 infrastructure（container 除外） | 0 | 0 |
| domain/interfaces 行数 | 456 | — |
| Store 绑定适配器文件数 | 2 | 0 |
| Store 绑定适配器行数 | 164 | 0 |
| 接口/适配器层总行数（严格口径） | 823 | ≤828（减少 1/3） |
| 全仓库 Python 行数 | 50,577 | 持续下降 |

每完成一个工作包重新采集并更新本文件；任何指标不得回退。