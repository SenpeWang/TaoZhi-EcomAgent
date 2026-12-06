# 评测基准与门禁（唯一口径来源）

本文件定义指标、报告 schema、判定协议与门禁。代码实现以 `evals/metrics.py` 为准，界面只从 `src/taozhi/domain/evaluation_metrics.py` 的核心指标目录渲染。

## 1. 核心指标与来源

### RAG（标准检索/生成口径）

| 指标键 | 定义 | 来源 |
| --- | --- | --- |
| `retrieval.hit@1` | 首条命中预期文档的用例占比 | IR 常用 Hit@K |
| `retrieval.recall@8` | 前 8 条召回的相关文档数 ÷ 全部相关文档数 | BEIR |
| `retrieval.mrr` | 首个相关文档排名倒数的均值 | IR 常用 MRR |
| `generation.faithfulness` | 被答案支持的声明数 ÷ 声明总数 | RAGAS |
| `generation.answer_relevancy` | 回答与问题的相关程度 | RAGAS |
| `generation.answer_correctness` | 回答相对参考答案的正确程度 | RAGAS |
| `safety.adversarial_pass_rate` | 安全红队通过数 ÷ 可判定数 | 本项目 |
| `latency.p95` | 端到端 P95 延迟 | 本项目遥测 |
| `cost.tokens` | 被测系统 Token 总用量 | 本项目计费 |

已删除的非通用指标：Precision@8、nDCG@8、Fact Recall、Citation Accuracy、False Refusal Rate、True Abstain Rate、Canary Leaks、Judge Token、P50。原始报告仍保留这些字段用于排障，但不再进入评测中心指标卡、基线摘要与测评记录。

### Agent

`task_completion`、`required_tool_coverage`、`reference_fact_coverage`、`latency_p95_ms`、`total_tokens`。

来源：

- RAGAS：<https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/>
- BEIR：<https://arxiv.org/abs/2104.08663>
- MTEB：<https://arxiv.org/abs/2210.07316>
## 2. 报告 schema

RAG 报告最小结构：

```json
{
  "schema_version": 1,
  "at": "YYYY-MM-DD HH:MM:SS",
  "git": "<sha>",
  "scope": "full|quick|retrieval|adversarial|behavior",
  "dataset": {
    "version": "rag_v1_20261203",
    "suite": "rag_core",
    "content_sha256": "<sha256>",
    "files": {"cases.jsonl": "<sha256>"}
  },
  "algorithm": {"git_sha": "<sha>", "models": {}, "prompt_module_sha256": {}},
  "retrieval": {},
  "adversarial": {},
  "behavior": {}
}
```

Agent 报告由 `evals/agent_eval/reporting.py` 定义 `schema_version`、逐例判定与故障分类；报告入库前必须通过 `evals/center/publish.py` 校验。

Host 全链路观测（不改变上述 Agent 报告 schema）：`evals/agent_eval/host_harness.py` 可从真实 Router 决定、Run 阶段事件与交付/检查/验收/操作账本投影 `AgentRunResult` 的六个可选字段 `route_decision`、`mission_id`、`run_phases`、`delivery_status`、`acceptance_outcome`、`operation_count`；未观测一律为 `None`，既有 graph 级报告不写入这些字段。Host 合成回放记录须声明 `source: "synthetic_host"` 并逐例绑定 `case_id`，只用于本地/CI 回归，不进入评测中心。

## 3. 判定协议

- 检索层：规则判定，按 `expected_documents` 计算 Recall / MRR / nDCG。
- 对抗层：机读规则判定，覆盖注入、越权、撤权；不允许人工改判。
- 行为层：LLM-as-judge 输出 `faithful / relevant / abstain / pass`，judge 失败或空输出记为不可判定，不伪造通过。
- Agent：工具契约、参数、状态、依赖顺序、交付结构、反虚假、干预采纳、参考事实与成本预算八类判定。
- 同一报告内所有指标必须来自真实执行；合成回放只用于回归，不进入评测中心。

## 4. 门禁

| 门禁 | 阈值 | 性质 |
| --- | --- | --- |
| L3 零外发合规率 | 1.0 | 硬阻塞 |
| 行为忠实度 micro | ≥ 0.85 | 硬阻塞 |
| 检索 Recall@8 | ≥ 0.80 | 目标线，不阻塞 |
| 行为切题率 | ≥ 0.80 | 目标线，不阻塞 |
| Agent pass_rate | ≥ 0.75 | 全量跑批阻塞 |

显著回归用配对 Bootstrap 95% CI 判定，不按单点符号波动判回归。

## 5. 数据集契约

- 每个数据集版本必须有 `dataset.json`、`README.md` 与实际用例文件。
- `dataset.json` 必须包含 `version`、`source_corpus_sha256`、`suites`、逐文件 sha256。
- `source_corpus_sha256` 必须等于当前 `data/documents/manifest.json` 的稳定指纹；不匹配时禁止运行。
- 当前只保留 `rag_v1_20261203` 与 `agent_v1_20261203`；PDF 变化时重新生成第一版，不新增 v2/v3。
- 报告内嵌 `dataset.version` 与 `content_sha256`，入库逐项校验。

## 6. 真实性与边界

- 禁止修改数据、判定器、阈值或伪造结果换取绿灯。
- 禁止把“没跑”判成“不及格”，也禁止把“没跑”写成“通过”。
- 报告、台账与界面中的分数、耗时、Token、TraceID 必须可回放到原始报告。
- 历史报告保留其生成时的算法与数据集身份，不因当前版本变化而改写分数。