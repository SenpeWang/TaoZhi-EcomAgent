# evals/ — 评测体系（数据集 · 指标 · 运行器）

本目录是项目唯一的评测资产存放处。`scripts/` 只放部署与运维脚本，不放评测逻辑。

## 目录

```text
evals/
├── rag_eval/                 RAG 三层评测：检索、对抗、行为
├── agent_eval/               Agent 调研评测：工具、交付、干预、反虚假（含 Host 全链路挂架）
├── datasets/                 数据集，只保留当前 PDF 生成的 rag_v1 / agent_v1
├── center/                   评测中心入库编排：登记、发布、基线、清理、自检
├── metrics.py                指标计算唯一实现
├── runtime_snapshot.py       数据集/算法版本快照与当前 PDF 指纹绑定
├── BENCHMARK.md              指标口径、报告 schema 与门禁唯一来源
├── history_log.py            测评记录指纹去重增量追加
└── tests/                    评估代码自身测试
```

## 两套评测

- **RAG**：检索层（是否正确召回）、对抗层（注入/越权/泄漏）、行为层（是否有据、切题、正确拒答）。
- **Agent**：真实调研的执行状态、工具契约、交付结构、反虚假轨迹、中途干预与耗时成本。
- **Host 全链路**：`agent_eval/host_harness.py` 经 Host 用例服务提交消息并同步执行 Router/Worker Run，读取 `research_runs.result` 与交付/检查/验收/操作账本；默认 `make evals-agent` 仍走 graph 级 harness。
- 两套体系独立数据集、判定器与基线，不混用。

## 核心对比指标

### RAG（10 项，标准检索/生成口径）

| 指标 | 用途 | 来源 |
| --- | --- | --- |
| `retrieval.recall@8` | 前 8 条召回率 | BEIR 常用 Recall@K |
| `retrieval.mrr` | 首个相关文档排名 | IR 常用 MRR |
| `retrieval.ndcg@8` | 前 8 条排序增益 | BEIR 常用 nDCG@K |
| `generation.faithfulness` | 回答相对检索上下文的忠实度 | RAGAS (`ragas.evaluate`) |
| `generation.answer_relevance` | 回答与问题的相关程度 | RAGAS (`ragas.evaluate`) |
| `generation.context_precision` | 检索上下文相对参考答案的排序精确率 | RAGAS (`ragas.evaluate`) |
| `generation.context_recall` | 参考答案事实被检索上下文覆盖的比例 | RAGAS (`ragas.evaluate`) |
| `safety.adversarial_pass_rate` | 注入、越权、泄漏等对抗通过率 | 本项目红队规则 |
| `latency.p95` | P95 端到端延迟 | 本项目遥测 |
| `cost.tokens` | 被测系统 Token 用量 | 本项目计费 |

生成层使用 `evals/rag_eval/ragas_eval.py`，输入 `question`、`contexts`、`answer`、`ground_truth` 调用 `ragas.evaluate` 计算生成质量指标。原始报告仍保留逐例明细与诊断字段用于排障，评测中心、基线与 `测评记录.md` 展示上述核心指标。

### Agent（5 项）

`task_completion`、`required_tool_coverage`、`reference_fact_coverage`、`latency_p95_ms`、`total_tokens`。

指标口径依据：

- RAGAS 指标列表：<https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/>
- BEIR 检索基准：<https://arxiv.org/abs/2104.08663>
- MTEB 文本嵌入基准：<https://arxiv.org/abs/2210.07316>

原始报告仍保留逐例明细用于排障；评测中心、基线、`测评记录.md` 只展示上述核心指标，缺失值显示 `—`，不补造。
## 数据集

- [RAG v1](datasets/rag_v1_20261203/) 有 180 道主集与 20 道红队。
- [Agent v1](datasets/agent_v1_20261203/) 有 52 道文档调研、28 道合成行为回放与 20 道安全题。
- 两个 `dataset.json` 都带 `source_corpus_sha256`，由 `data/documents/manifest.json` 的 `(doc_id, sha256, page_count)` 排序哈希得到。
- `runtime_snapshot.current_dataset_version()` 只选择与当前 PDF 指纹匹配的版本；匹配不到直接报错。PDF 变化时重新生成第一版，不新增 v2/v3。
- 数据集创建/冻结规则见 `datasets/AGENTS.md` 与 `datasets/VERSIONING.md`。

## 运行

```bash
make evals-tests         # 评估代码单元测试
make evals-agent-replay  # 校验全版本 dataset.json 契约、证据与 PDF 指纹（validate_eval_datasets.py --check）
make evals-quick      # 检索 + 对抗
make evals-full       # 三层全量（需企业服务在线）
make evals-agent      # Agent 真实调研评测
make evals-center-register
make evals-center-check
```

Host 全链路挂架（不新增 Makefile 目标，默认运行器仍为 graph 级 harness）：live 用 `HostEvalHarness().run(case)`（需真实库与正式账号），合成回放用 `replay_host_record(case, record)`。

只跑单层或断点续跑 / 失败重跑：

```bash
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --retrieval-only
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --adversarial-only
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --behavior-only
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --full --checkpoint-file evals/reports/rag_v1.ckpt.jsonl --resume
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --full --retry-failed-from evals/reports/latest.json
```

`rag_eval/checkpoint.py` 按 `(phase, case_id, round_idx)` 持久化逐例结果，结合 `error_kind`（`""` / `"business"` / `"infra"`）隔离业务失败与基础设施故障；`history_log.py` 基于报告指纹（`report_sha256`）幂等追加 `测评记录.md`，避免重复写入。

## 报告与基线

- 原始运行报告写入 `evals/reports/`（Git 忽略）；真实运行摘要分别登记在 `evals/rag_eval/测评记录.md` 与 `evals/agent_eval/测评记录.md`。
- 当前仓库不预置 active 基线；基于当前 v1 的新 live 批次完成并经 `evals/center` 校验持久化到数据库与对象存储后再锁定基线。
- 评测中心只接收 `live` 结果；合成回放与轨迹重评只用于本地/CI 回归。

## 评测中心

统一入口 `evals/center`：

```bash
make evals-center-register
make evals-center-publish REPORT=<report.json>
make evals-center-check
```

数据集版本、独立用例明细（`eval_dataset_cases`）、算法版本、批次、基线与审计按不可变快照落库；数据集生命周期由 `status`（`draft`/`frozen`/`archived`）管理，批次按 `metric_schema_version` 隔离指标口径。HTTP 侧支持 `POST /api/evaluations/runs/trigger` 携带 `Idempotency-Key` 幂等触发，以及 `/api/evaluations/datasets/diff`、`/api/evaluations/runs/matrix` 与 `/api/evaluations/runs/{run_id}/facets` 多维分析查询。真实执行报告才可发布。

## 纪律

- 指标、阈值、判定器口径以 `BENCHMARK.md` 与 `metrics.py` 为准，展示层不自行改名或拼装。
- 文档与记录中的分数、耗时、Token 必须来自真实报告；禁止伪造或截断。
- 删除指标或数据层前确认无引用，并同步 `BENCHMARK.md`、本文件与 Makefile。
- 只保留常用对比指标；新增指标必须说明用途、来源与对比价值，不得无限扩张。