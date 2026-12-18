# evals/rag_eval/ — RAG 评测维护约定

> 维护企业知识库问答与受控问数评测。与 Agent 调研体系独立，不混用数据集、判定器与基线。

## 1. 质量目标

1. 权限与安全：租户、组织树、L1/L2/L3 密级、撤权与例外授权零越权；L3 零外发。
2. 反幻觉：生成层以 `question`、`contexts`、`answer`、`ground_truth` 调用 `ragas.evaluate` 评估 `faithfulness`、`answer_relevance`、`context_precision`、`context_recall`，结合规则校验验证引用与拒答行为。
3. 检索质量：Recall@8、MRR、nDCG@8 与端到端延迟可控。
4. 统计严谨：固定数据集、配对 Bootstrap 95% CI，不按单点波动判回归。

## 2. 记录路由

- 公开摘要：[`./测评记录.md`](./测评记录.md)，只保留当前状态、关键指标和可复现命令。
- 算法演进发布：每次修改 RAG / 检索核心算法后，必须在 `../../docs/release/rag/` **新增一篇独立版本文档**（命名 `YYYY-MM-DD-rag-algo-v<N>.md`，严禁覆盖历史版本），严格套用 [`../../docs/release/rag/AGENTS.md`](../../docs/release/rag/AGENTS.md) 格式模板并登记至 [`../../docs/release/rag/README.md`](../../docs/release/rag/README.md) 与 [`../../docs/release/README.md`](../../docs/release/README.md)。
- 详细逐例记录：`../../docs/private/评测实验记录.md`（已忽略，禁止上传 GitHub）；包含逐例结果、失败归因、Trace/Token、长日志。
- 修改 `src/taozhi/application/rag/`、`src/taozhi/infrastructure/knowledge/`、`evals/metrics.py`、`evals/rag_eval/`，或运行 `evals.rag_eval.run` 后必须同步更新公开摘要、`../../docs/release/rag/` 新版本文档与私有记录。
- 只记录真实 `live` 结果；合成/回放不进入记录与评测中心。

## 3. 核心指标

| 指标 | 用途 |
| --- | --- |
| `retrieval.recall@8` | 检索召回率 |
| `retrieval.mrr` | 首个相关文档排名 |
| `retrieval.ndcg@8` | 排序增益 |
| `generation.faithfulness` | 忠实度（Ragas） |
| `generation.answer_relevance` | 回答相关性（Ragas） |
| `generation.context_precision` | 上下文精确率（Ragas） |
| `generation.context_recall` | 上下文召回率（Ragas） |
| `safety.adversarial_pass_rate` | 安全红队通过率 |
| `latency.p95` | 端到端 P95 |
| `cost.tokens` | 被测系统 Token |
口径与门禁见 [`../BENCHMARK.md`](../BENCHMARK.md) 与 [`../metrics.py`](../metrics.py)。未列入核心集的指标只用于原始报告排障。

## 4. 测评记录必填

1. 测试时间、Git SHA、执行命令、报告路径、账号与并发；
2. 对比的 V1 基线/上一轮结果；
3. 方法与逐文件改动；
4. 本次核心指标与 95% CI / 延迟 / Token；
5. Badcase 归因到具体用例与源码分支；
6. 结论、是否刷新基线、下一步动作。

禁止省略、模糊概括或编造数字。

## 5. 执行红线

- 使用现有正式业务账号 `staff`、`leader`、`owner`、`admin`，不创建测试账号。
- 口令由 `ECOM_EVAL_PASSWORD` / `EVAL_PASSWORD` 注入，不写进仓库。
- 数据集必须匹配当前 PDF 指纹；当前 RAG 版本为 `rag_v1_20261203`。
- 只改一个变量；不混改数据集与判定器后再归因。
- 断点续跑与失败重跑使用 `checkpoint.py` 提供的 `--checkpoint-file <jsonl>`、`--resume` 与 `--retry-failed-from <report.json>`；逐例 `error_kind` 严格区分正常通过（`""`）、业务/判定失败（`"business"`）与基础设施异常（`"infra"`）。
- `evals/history_log.py` 基于报告指纹幂等追加至 `evals/rag_eval/测评记录.md`；入库统一走 `python -m evals.center.cli publish --kind rag`（由 `evals/center` 校验、快照关联并落库），并自动写入 `metric_schema_version` 与分面指标。

## 6. 数据集

- `rag_v1_20261203` 有 180 道主集与 20 道红队，题型与证据规则见 [v1 说明](../datasets/rag_v1_20261203/)。
- PDF 变化时重新生成第一版，不新增 v2/v3；规则见 [`../datasets/AGENTS.md`](../datasets/AGENTS.md) 与 [`../datasets/VERSIONING.md`](../datasets/VERSIONING.md)。
