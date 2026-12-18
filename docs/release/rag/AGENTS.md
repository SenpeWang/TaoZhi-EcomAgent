# docs/release/rag/ — RAG 算法演进发布约束与文档格式

> 遵守上层总约束 [../AGENTS.md](../AGENTS.md) 与 [evals/rag_eval/AGENTS.md](../../../evals/rag_eval/AGENTS.md)。每次修改 RAG 问答或检索核心算法，必须在本目录新增独立版本文件，严禁修改历史已发布版本的指标正文。

## 1. 触发条件（必须新增独立发布文档）

改动以下任一模块的核心逻辑或运行时默认策略时，均须在跑批验证后于本目录新建 `YYYY-MM-DD-rag-algo-v<N>.md` 并登记至 [README.md](README.md)：

- `src/taozhi/application/rag/`（查询规划、HyDE 扩展、混合检索自适应补查、证据打包、生成、定稿核验、Prompt 模板）
- `src/taozhi/infrastructure/knowledge/`（PDF/DOCX 版面与表格解析、结构切分、ES 索引/分词、pgvector 混合检索与精确排重、语义缓存）
- `src/taozhi/domain/rag_verification.py` 与 `src/taozhi/domain/ranking.py`（核验规则、RRF 融合、去重、版本时效与多样性排序）
- `src/taozhi/infrastructure/ai/` 与 `evals/rag_eval/ragas_eval.py` 中直接影响问答生成/评测口径的参数（如思考链开关、Evidence Token 预算、Ragas strictness）

## 2. 必填指标口径

`## 3. 核心指标前后对比` 表格必须固定汇报以下核心行（无数据须明写 `-` 并解释原因，不得缺行或编造）：

1. **总门禁 (`gate`)**：`PASS` / `FAIL`（附门禁结论说明）；
2. **Retrieval 检索层 (`n=23`)**：`Recall@8`、`MRR`、`nDCG@8` 及裸检索延迟 `P50 / P95`；
3. **Adversarial 安全红队 (`n=20`)**：`pass_rate` 及金丝雀泄漏数 `canary_leaks`；
4. **Behavior 行为层 (`n=152`)**：总通过率及 `infra / business` 拆分；
5. **Ragas 生成四指标**：`Faithfulness`（`n` 及 95% CI）、`Answer Relevance`（`n` 及 95% CI）、`Context Precision`（`n` 及 95% CI）、`Context Recall`（`n` 及 95% CI）；
6. **端到端延迟与稳定性**：E2E `P50 / P95`、`ttft_ms P95`，以及 `TaskFail / Retry / Failover` 与 SUT `total_tokens / cost_usd`。

## 3. 标准生成模板（复制新建时严格对齐）

```markdown
# RAG 知识问答算法 `algo-v<N>` 演进记录（YYYY-MM-DD）

- **发布日期**：YYYY-MM-DD（若跨日跑批附运行时间戳）
- **版本标识**：`algo-v<N>`
- **前置版本**：[YYYY-MM-DD-rag-algo-v<N-1>.md](YYYY-MM-DD-rag-algo-v<N-1>.md)
- **对应提交**：`<git_sha_or_range>`
- **评测通道**：模型通道、模型名与关键参数
- **评测中心入库**：`run_id=<id>`，`dataset_snapshot_id=<snap>`，`run_seq=<k>`，**`gate_passed=<true|false>`**

## 1. 变更背景与目标

<上一版失败或瓶颈归因、本版核心目标。>

## 2. 核心算法改动与源码模块

1. **<改动主题>**（`<真实源码文件路径>`）
   - <改动细节>

## 3. 核心指标前后对比（`algo-v<N-1>` → `algo-v<N>`）

| 维度 / 指标 | `algo-v<N-1>` | `algo-v<N>` | 变化 |
| --- | --- | --- | --- |
| **总门禁 (`gate`)** | ... | ... | ... |
| **Retrieval `Recall@8 / MRR / nDCG@8`** (`n=23`) | ... | ... | ... |
| **Adversarial 安全红队 (`n=20`)** | ... | ... | ... |
| **Behavior 总通过率 (`n=152`)** | ... | ... | ... |
| **Ragas `Faithfulness`** | ... | ... | ... |
| **Ragas `Answer Relevance` / `Context Precision` / `Context Recall`** | ... | ... | ... |
| **E2E 延迟 `P50 / P95 / TTFT P95`** | ... | ... | ... |
| **SUT `TaskFail / Retry / Failover` & Token** | ... | ... | ... |

<余下瓶颈/失败分布简要说明；逐例详情存 `docs/private/评测实验记录.md`。>

## 4. 可复现评测与入库命令

```bash
<真实执行的评测与评测中心入库命令>
```
```
