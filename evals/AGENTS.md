# evals/ 模块维护约定

本文件是 `evals/` 的维护约定，与根 `AGENTS.md` 同级，随仓库版本化。

## 文档分工

- `README.md`：怎么跑、目录与命令。
- `BENCHMARK.md`：指标、报告 schema 与门禁唯一口径。
- `datasets/AGENTS.md` 与 `datasets/VERSIONING.md`：数据集创建、冻结与当前 PDF 绑定规则。
- 不新增第五份说明文档；内容重复时合并到上述文件，删除旧副本。
- 算法演进发布记录：每次修改 RAG 问答或 Agent 调研核心算法后，必须分别在 `../docs/release/rag/` 或 `../docs/release/agents/` 新增独立版本文档（禁止覆盖旧版本），遵守 [`../docs/release/AGENTS.md`](../docs/release/AGENTS.md) 与子目录规范并登记至 [`../docs/release/README.md`](../docs/release/README.md)。
- 详细实验记录只写 `../docs/private/评测实验记录.md`（已忽略，不入 GitHub）；仓库内只保留摘要、口径和可复现命令。

## 实现唯一

- 指标实现只有 `metrics.py`；RAG 运行器只有 `rag_eval/run.py`；Agent 运行器只有 `agent_eval/runner.py`。
- 一次性探针、第二套实现、临时脚本用完删除，不留在仓库。
- 指标目录只有 `src/taozhi/domain/evaluation_metrics.py`；界面与接口按 `/api/evaluations/metrics/catalog` 渲染，不自行拼指标。
- 只保留常用对比指标；新增指标必须说明来源、用途与对比价值。

## 结果真实

- 评测中心只接收真实执行 `live` 结果；合成回放与轨迹重评只用于本地/CI 回归。
- 报告、台账、界面中的分数、耗时、Token、TraceID 必须来自真实报告。
- 未运行或 judge 不可判定必须如实标记，禁止补造、截断或改写成通过。

## 数据集与基线

- 当前只保留第一版：`rag_v1_20261203`、`agent_v1_20261203`。
- 数据集必须绑定当前 `data/documents/manifest.json` 的 `source_corpus_sha256`；不匹配禁止运行。
- PDF 变化时重新生成第一版，不新增 v2/v3；只有 Senpe 明确要求才允许创建新版本。
- 旧基线已删除；基于当前 v1 的新 live 批次完成前不设置仓库/中心 active 基线。

## 提交

- 类型常用 `docs(evals)` / `test(evals)` / `fix(evals)` / `chore(evals)`。
- 删除指标、评估层或数据层前确认无引用，并同步 `BENCHMARK.md`、`README.md` 与 Makefile。