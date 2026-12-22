# docs/release/rag/ — RAG 算法演进发布模板

> 遵守 [../AGENTS.md](../AGENTS.md) 与 [evals/rag_eval/AGENTS.md](../../../evals/rag_eval/AGENTS.md)。

## 1. 触发模块

改动以下任一模块的核心逻辑或运行时默认策略并完成跑批后，须新增 `YYYY-MM-DD-rag-algo-v<N>.md`：

- `src/taozhi/application/rag/`（查询规划、HyDE、混合检索自适应补查、证据打包、生成、定稿核验、Prompt）
- `src/taozhi/infrastructure/knowledge/`（PDF/DOCX 解析、结构切分、ES 索引/分词、pgvector 混合检索与排重、语义缓存）
- `src/taozhi/domain/rag_verification.py`、`src/taozhi/domain/ranking.py`（核验规则、RRF 融合、去重与排序）
- `src/taozhi/infrastructure/ai/`、`evals/rag_eval/ragas_eval.py` 中直接影响问答生成或评测口径的参数

## 2. 标准模板（缺数据项明写 `-` 并说明原因，不得缺行）

```markdown
# RAG 知识问答算法 `algo-v<N>` 演进记录（YYYY-MM-DD）

- **发布日期**：YYYY-MM-DD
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
