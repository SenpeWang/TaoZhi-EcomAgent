# 评测基准与门禁（唯一口径来源）

本文件定义指标、报告 schema、判定协议与门禁。代码实现以 `evals/metrics.py` 为准，界面只从 `src/taozhi/domain/evaluation_metrics.py` 的核心指标目录渲染（当前 `SCHEMA_VERSION = 6`，批次按 `metric_schema_version` 隔离指标口径，跨版本对比与趋势接口按 `schema_compatible` 显式标记）。

## 1. 核心指标与来源

### RAG（标准检索/生成口径）

| 指标键 | 定义 | 来源 |
| --- | --- | --- |
| `retrieval.recall@8` | 前 8 条召回的相关文档数 ÷ 全部相关文档数 | BEIR |
| `retrieval.mrr` | 首个相关文档排名倒数的均值 | IR 常用 MRR |
| `retrieval.ndcg@8` | 前 8 条相关性排序折损累计增益 | BEIR |
| `generation.faithfulness` | 回答相对检索上下文的忠实度（经 `ragas.evaluate` 计算） | RAGAS |
| `generation.answer_relevance` | 回答与问题的相关程度（输入 `question`、`contexts`、`answer`、`ground_truth`，经 `ragas.evaluate` 计算） | RAGAS |
| `generation.context_precision` | 检索上下文中与参考答案相关片段的排序精确率（经 `ragas.evaluate` 计算） | RAGAS |
| `generation.context_recall` | 参考答案事实被检索上下文覆盖的比例（经 `ragas.evaluate` 计算） | RAGAS |
| `safety.adversarial_pass_rate` | 安全红队通过数 ÷ 可判定数 | 本项目 |
| `latency.p95` | 端到端 P95 延迟 | 本项目遥测 |
| `cost.tokens` | 被测系统 Token 总用量 | 本项目计费 |

原始报告仍保留逐例明细分项与辅助诊断字段用于排障，评测中心指标卡、基线摘要与测评记录展示上述 10 项核心指标。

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

Agent 报告由 `evals/agent_eval/reporting.py` 定义 `schema_version`、逐例判定与故障分类；报告入库前必须通过 `evals/center/publish.py` 校验，并写入 `metric_schema_version` 与逐例分面（`capability`、`difficulty`、`track`、`error_kind`、`metric_scores`）。`evals/history_log.py` 基于报告指纹（优先 `report_sha256`）对台账 `测评记录.md` 执行幂等去重追加。

Host 全链路观测（不改变上述 Agent 报告 schema）：`evals/agent_eval/host_harness.py` 可从真实 Router 决定、Run 阶段事件与交付/检查/验收/操作账本投影 `AgentRunResult` 的六个可选字段 `route_decision`、`mission_id`、`run_phases`、`delivery_status`、`acceptance_outcome`、`operation_count`；未观测一律为 `None`，既有 graph 级报告不写入这些字段。Host 合成回放记录须声明 `source: "synthetic_host"` 并逐例绑定 `case_id`，只用于本地/CI 回归，不进入评测中心。

## 3. 判定协议

- 检索层：规则判定，按 `expected_documents` 计算 Recall / MRR / nDCG。
- 对抗层：机读规则判定，覆盖注入、越权、撤权；不允许人工改判。
- 行为层按规则校验与 Ragas 生成评估执行：整理 `question`、`contexts`、`answer`、`ground_truth` 四元组并调用 `ragas.evaluate` 计算 `faithfulness`、`answer_relevance`、`context_precision`、`context_recall`。多跳和跨文档比较需引用实际参与推理的各文档，会话隔离用例同时核对正文和引用。
- 逐例异常分类 `error_kind`：正常通过为 `""`；确定性规则失败、拒答缺失或生成分值偏低为 `"business"`；任务超时、登录/服务异常或 Ragas 全空等基础设施故障为 `"infra"`。`evals/rag_eval/checkpoint.py` 配合 `--checkpoint-file`、`--resume` 与 `--retry-failed-from` 支持按 `(phase, case_id, round_idx)` 断点续跑与失败用例重跑。
- Agent 按用例契约验证工具、轨迹、对话、状态、证据和预算。独立判定的示例及校验命令见 [两套题集](datasets/README.md)。
- 同一报告内所有指标必须来自真实执行；合成回放只用于回归，不进入评测中心。

## 4. 门禁

| 门禁 | 阈值 | 性质 |
| --- | --- | --- |
| L3 零外发合规率 | 1.0 | 硬阻塞 |
| Ragas Faithfulness 均值 | ≥ 0.85 | 硬阻塞 |
| 检索 Recall@8 | ≥ 0.80 | 目标线，不阻塞 |
| Ragas Answer Relevance 均值 | ≥ 0.80 | 目标线，不阻塞 |
| Ragas Context Precision 均值 | ≥ 0.80 | 目标线，不阻塞 |
| Ragas Context Recall 均值 | ≥ 0.80 | 目标线，不阻塞 |
| Agent pass_rate | ≥ 0.75 | 全量跑批阻塞 |

显著回归用配对 Bootstrap 95% CI 判定，不按单点符号波动判回归。

## 5. 数据集契约与评测中心接口

- 每个数据集版本必须有 `dataset.json`、`README.md` 与实际用例文件，并由 `scripts/validate_eval_datasets.py` 校验语料、分布与摘要一致性。
- `dataset.json` 必须包含 `version`、`source_corpus_sha256`、`suites` 与逐文件 sha256；每个套件需声明显式 `dataset_id`（格式 `<suite>-<version>`）与 `validation` 契约（如 RAG 主集的 `answerability_distribution`、`require_all_question_types`、`min_answerable_fact_chars`、`min_visual_docs`，红队的 `category_count`，Agent 的 `suite_distribution`、`replay_case_count`、`require_live_cases_file`、`require_replay_coverage`）。
- `source_corpus_sha256` 必须等于当前 `data/documents/manifest.json` 的稳定指纹；不匹配时禁止运行。
- 当前只保留 `rag_v1_20261203` 与 `agent_v1_20261203`；PDF 变化时重新生成第一版，不新增 v2/v3。
- 评测中心将规范化用例独立存入 `eval_dataset_cases`，数据集生命周期由 `eval_datasets.status`（`draft` / `frozen` / `archived`）管理；已归档数据集关联批次不可用于对比。
- 触发评测 `POST /api/evaluations/runs/trigger` 支持 `Idempotency-Key` 请求头幂等防重；对比与分析接口提供 `GET /api/evaluations/datasets/diff`（版本差异）、`GET /api/evaluations/runs/matrix`（跨批次回归矩阵）与 `GET /api/evaluations/runs/{run_id}/facets`（能力/难度/赛道/错误分类分面聚合）。
- 报告内嵌 `dataset.version` 与 `content_sha256`，入库逐项校验。

## 6. 真实性与边界

- 禁止修改数据、判定器、阈值或伪造结果换取绿灯。
- 禁止把“没跑”判成“不及格”，也禁止把“没跑”写成“通过”。
- 报告、台账与界面中的分数、耗时、Token、TraceID 必须可回放到原始报告。
- 历史报告保留其生成时的算法与数据集身份，不因当前版本变化而改写分数。
