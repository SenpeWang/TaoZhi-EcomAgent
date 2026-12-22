# evals/ 模块维护约定

## 文档分工

- `README.md`：运行方式、目录与命令。
- `BENCHMARK.md`：指标、报告 schema 与门禁唯一口径。
- `datasets/AGENTS.md` 与 `datasets/VERSIONING.md`：数据集冻结与语料绑定规则。
- 不新增第五份顶层说明文档；内容重复时合并并删除旧副本。
- 算法演进发布按 [../docs/release/AGENTS.md](../docs/release/AGENTS.md) 归档；逐例明细、日志与 Trace 仅写 `docs/private/评测实验记录.md`。

## 实现唯一

- 指标实现只有 `metrics.py`，RAG 运行器只有 `rag_eval/run.py`，Agent 运行器只有 `agent_eval/runner.py`；一次性探针与临时脚本用完即删。
- 指标目录只有 `src/taozhi/domain/evaluation_metrics.py`；界面与接口按 `/api/evaluations/metrics/catalog` 渲染，不自行拼指标。
- 新增指标必须说明来源、用途与对比价值。

## 结果真实与基线

- 评测中心只接收真实 `live` 结果；合成回放与轨迹重评仅用于本地/CI 回归。
- 报告、台账、界面中的分数、耗时、Token、TraceID 必须来自真实报告；未运行或 judge 不可判定须如实标记，禁止补造或改写为通过。
- 基于当前 v1（`rag_v1_20261203`、`agent_v1_20261203`）的新 live 批次完成前，不设置评测中心 active 基线。
- 删除指标、评估层或数据层前确认无引用，并同步 `BENCHMARK.md`、`README.md` 与 `Makefile`。
