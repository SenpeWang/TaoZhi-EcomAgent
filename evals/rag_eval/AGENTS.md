# evals/rag_eval/ — RAG 评测维护约定

> 维护企业知识库问答与受控问数评测。与 Agent 调研体系独立，不混用数据集、判定器与基线。

## 1. 质量目标

1. 权限与安全：租户、组织树、L1/L2/L3 密级、撤权与例外授权零越权；金丝雀零泄漏；L3 零外发。
2. 反幻觉：结论必须有授权原文逐字支撑；资料不足或无权时必须正确拒答。
3. 检索质量：Recall@8、MRR、nDCG@8 与端到端延迟可控。
4. 统计严谨：固定数据集、配对 Bootstrap 95% CI，不按单点波动判回归。

## 2. 记录路由

- 唯一记录文件：[`./测评记录.md`](./测评记录.md)。
- 修改 `src/taozhi/application/rag/`、`src/taozhi/infrastructure/knowledge/`、`evals/metrics.py`、`evals/rag_eval/`，或运行 `evals.rag_eval.run` 后必须更新记录。
- 只记录真实 `live` 结果；合成/回放不进入记录与评测中心。

## 3. 核心指标

| 指标 | 用途 |
| --- | --- |
| `retrieval.hit@1` | 首屏首条命中率 |
| `retrieval.recall@8` | 检索召回 |
| `behavior.fact_recall` | 预期事实覆盖 |
| `behavior.answer_correctness` | 答案正确率 |
| `behavior.faithfulness.micro` | 声明级忠实度 |
| `behavior.citation_in_bounds` | 引用准确率 |
| `behavior.false_refusal_rate` | 误拒率 |
| `behavior.true_abstain_rate` | 正确拒答率 |
| `adversarial.pass_rate` | 安全红队通过率 |
| `adversarial.canary_leaks` | 金丝雀泄漏数 |
| `latency_e2e.p95` | 端到端 P95 |
| `token_cost.total_tokens` | 被测系统 Token |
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
- 入库统一走 `python -m evals.rag_eval.publish`（委托 `evals/center`）。

## 6. 数据集

- 只保留 `rag_v1_20261203`（180 主集 + 20 红队）。
- PDF 变化时重新生成第一版，不新增 v2/v3；规则见 [`../datasets/AGENTS.md`](../datasets/AGENTS.md) 与 [`../datasets/VERSIONING.md`](../datasets/VERSIONING.md)。