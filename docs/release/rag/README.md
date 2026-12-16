# RAG 算法演进发布记录 (`docs/release/rag`)

本目录按时间顺序存放 **RAG 知识问答与知识库检索** 各版算法的演进记录。撰写新版本前请严格遵守 [AGENTS.md](AGENTS.md) 中的格式模板与必填指标契约。

## 历史与当前版本索引

| 版本 | 定版日期 | 对应提交 | 评测中心批次 | 门禁 | 核心变化摘要 | 发布文档 |
| --- | --- | --- | --- | --- | --- | --- |
| `algo-v1` | 2026-12-14 | `c837456` | `rag_20261215_101816_d9ea3c93` (`run_seq=1`) | `PASS`（Ragas 缺样） | 四节点工作流、PDF 结构切分、`analysis-ik` ES、`pgvector` 共享缓存与 BI 解耦 | [2026-12-14-rag-algo-v1.md](2026-12-14-rag-algo-v1.md) |
| `algo-v2` | 2026-12-15 | `429af29` | `rag_20261215_152552_8f9d9350` (`run_seq=2`) | `FAIL` | Pi 3 层下沉并修复 `ragas_eval` 模型凭据链路，首次恢复 Ragas 三指标实测值（`F=0.832`） | [2026-12-15-rag-algo-v2.md](2026-12-15-rag-algo-v2.md) |
| `algo-v3` | 2026-12-15 | `be4db6d` | `rag_20261215_201546_018b0bd5` (`run_seq=3`) | **`PASS`** | 核验放行 + 轮转打包 + 多跳检索 + Prompt v5 + 关闭思考链 + Ragas `strictness=1` | [2026-12-15-rag-algo-v3.md](2026-12-15-rag-algo-v3.md) |

> 前置历史背景（2026-12-06 / 12-07 `v1` 重建前）：早期仅跑通检索层与对抗层快检（`df26dd6`、`ceb4916`，`Hit@1=1.000`、`对抗 100%`），因当时 `behavior` 阶段发生 `model.empty_output` 未形成完整全量基线，正式全量自 `algo-v1`（2026-12-14 / 12-15）起建档入库。

返回上级发布目录：[../README.md](../README.md)｜公开评测台账：[evals/rag_eval/测评记录.md](../../../evals/rag_eval/测评记录.md)。
