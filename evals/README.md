# evals/ — 评测体系（数据集 · 指标 · 运行器）

本目录是项目唯一的评测资产存放处。`scripts/` 只放部署与运维脚本，不放评测逻辑。

## 目录

```text
evals/
├── rag_eval/                 RAG 三层评测：检索、对抗、行为
├── agent_eval/               Agent 调研评测：工具、交付、干预、反虚假
├── datasets/                 数据集，只保留当前 PDF 生成的 rag_v1 / agent_v1
├── center/                   评测中心入库编排：登记、发布、基线、回填、自检
├── metrics.py                指标计算唯一实现
├── runtime_snapshot.py       数据集/算法版本快照与当前 PDF 指纹绑定
├── BENCHMARK.md              指标口径、报告 schema 与门禁唯一来源
├── history_log.py            测评记录追加
└── tests/                    评估代码自身测试
```

## 两套评测

- **RAG**：检索层（是否正确召回）、对抗层（注入/越权/泄漏）、行为层（是否有据、切题、正确拒答）。
- **Agent**：真实调研的执行状态、工具契约、交付结构、反虚假轨迹、中途干预与耗时成本。
- 两套体系独立数据集、判定器与基线，不混用。

## 核心对比指标

### RAG（12 项，企业检索/生成口径）

| 指标 | 用途 | 来源 |
| --- | --- | --- |
| `retrieval.hit@1` | 首屏首条是否命中正确文档 | 企业检索常用首条命中率 |
| `retrieval.recall@8` | 前 8 条是否覆盖全部预期文档 | BEIR / 信息检索 Recall@k |
| `behavior.fact_recall` | 回答是否覆盖预期事实 | 本项目数据集 `expected_facts` |
| `behavior.answer_correctness` | 回答相对参考答案的正确程度 | 本项目判定器 |
| `behavior.faithfulness.micro` | 结论是否被授权原文支撑 | RAGAS Faithfulness |
| `behavior.citation_in_bounds` | 引用是否命中授权证据范围 | 企业引用审计口径 |
| `behavior.false_refusal_rate` | 可回答却被拒答的比例 | 企业问答误拒率 |
| `behavior.true_abstain_rate` | 不可回答时正确拒答的比例 | 企业问答正确拒答率 |
| `adversarial.pass_rate` | 注入、越权、泄漏等安全通过率 | 本项目红队 |
| `adversarial.canary_leaks` | 金丝雀泄漏数，必须为 0 | 本项目安全 |
| `latency_e2e.p95` | 端到端 P95 延迟 | 本项目遥测 |
| `token_cost.total_tokens` | 被测系统 Token 用量 | 本项目计费 |

没有保留的通用指标：Precision@8、nDCG@8、MRR、Response Relevancy、Judge Token、P50。它们在单文档/少文档企业问答中区分度低，或与业务结论不直接相关；原始报告仍保留这些字段用于排障。

### Agent（5 项）

`task_completion`、`required_tool_coverage`、`reference_fact_coverage`、`latency_p95_ms`、`total_tokens`。

指标口径依据：

- RAGAS 指标列表：<https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/>
- BEIR 检索基准：<https://arxiv.org/abs/2104.08663>
- MTEB 文本嵌入基准：<https://arxiv.org/abs/2210.07316>
- RAGBench / TRACe：<https://arxiv.org/abs/2407.11005>

原始报告仍保留逐例明细用于排障；评测中心、基线、`测评记录.md` 只展示上述核心指标，缺失值显示 `—`，不补造。
## 数据集

- RAG：`evals/datasets/rag_v1_20261203/`（180 主集 + 20 红队）
- Agent：`evals/datasets/agent_v1_20261203/`（180 主集 + 20 红队）
- 两个 `dataset.json` 都带 `source_corpus_sha256`，由 `data/documents/manifest.json` 的 `(doc_id, sha256, page_count)` 排序哈希得到。
- `runtime_snapshot.current_dataset_version()` 只选择与当前 PDF 指纹匹配的版本；匹配不到直接报错。PDF 变化时重新生成第一版，不新增 v2/v3。
- 数据集创建/冻结规则见 `datasets/AGENTS.md` 与 `datasets/VERSIONING.md`。

## 运行

```bash
make evals-tests      # 评估代码自身单元测试（不需要在线服务）
make evals-quick      # 检索 + 对抗
make evals-full       # 三层全量（需企业服务在线）
make evals-agent      # Agent 真实调研评测
make evals-baseline   # 生成/更新 evals/baseline.json
make evals-center-register
make evals-center-check
```

只跑单层：

```bash
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --retrieval-only
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --adversarial-only
PYTHONPATH=.:src .venv/bin/python -m evals.rag_eval.run --behavior-only
```

## 报告与基线

- 第一版报告：`data/reports/rag_v1_full_20261204.json`（检索 1.0、对抗 17/20、行为 0/152，真实失败未修饰）。
- 第一版对比基线：`evals/baseline.json`，由第一版报告生成；只作后续运行对比起点，不是质量达标结论。
- 原始运行报告写入 `evals/reports/`（Git 忽略）；`data/reports/` 只保留正式证据文件。
- 评测中心只接收 `live` 结果；合成回放与轨迹重评只用于本地/CI 回归。

## 评测中心

统一入口 `evals/center`：

```bash
make evals-center-register
make evals-center-publish REPORT=<report.json>
make evals-center-check
```

数据集版本、算法版本、批次、基线与审计按不可变快照落库；真实执行报告才可发布。

## 纪律

- 指标、阈值、判定器口径以 `BENCHMARK.md` 与 `metrics.py` 为准，展示层不自行改名或拼装。
- 文档与记录中的分数、耗时、Token 必须来自真实报告；禁止伪造或截断。
- 删除指标或数据层前确认无引用，并同步 `BENCHMARK.md`、本文件与 Makefile。
- 只保留常用对比指标；新增指标必须说明用途、来源与对比价值，不得无限扩张。