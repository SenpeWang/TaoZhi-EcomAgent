# 算法演进发布目录 (`docs/release`)

本目录按体系拆分为 **`rag/`** 与 **`agents/`** 两个独立子目录，统一归档 RAG 知识问答与 Agent 智能调研每次算法迭代的公开演进记录。所有写作者须先阅读总约束 [AGENTS.md](AGENTS.md) 及对应子目录的格式规范。

## 子目录导航与规范入口

| 体系 | 发布记录目录 | 格式与生成约束 | 当前最新门禁通过版本 | 评测中心最新入库 |
| --- | --- | --- | --- | --- |
| **RAG 知识问答** | [rag/](rag/README.md) | [rag/AGENTS.md](rag/AGENTS.md) | `algo-v6`（[2026-12-18-rag-algo-v6.md](rag/2026-12-18-rag-algo-v6.md)） | `rag_20261218_133449_4e241d47` (`run_seq=6`, `PASS`) |
| **Agent 智能调研** | [agents/](agents/README.md) | [agents/AGENTS.md](agents/AGENTS.md) | `algo-v3`（[2026-12-16-agent-algo-v3.md](agents/2026-12-16-agent-algo-v3.md)） | `20261215_170351_219667_ecb9f9ce` (`run_seq=3`, `PASS`) |

## 演进总览（`v1 → v2 → v3 → v4 → v5 → v6`）

### RAG 知识问答线

| 版本 | 日期 | 提交 | 门禁 | 关键演进与指标里程碑 | 文档 |
| --- | --- | --- | --- | --- | --- |
| `algo-v1` | 2026-12-14 | `c837456` | `PASS`（Ragas 缺样） | 四节点状态机、`analysis-ik` ES、`pgvector` 缓存、BI 解耦；`Recall@8=0.957`、对抗 `100%`、`CiteValid=100%` | [2026-12-14-rag-algo-v1.md](rag/2026-12-14-rag-algo-v1.md) |
| `algo-v2` | 2026-12-15 | `429af29` | `FAIL` | Pi 3 层下沉 + `ragas_eval` 接入 `ModelRuntime`；首次产出 Ragas `Faithfulness=0.832`、`AR=0.436` | [2026-12-15-rag-algo-v2.md](rag/2026-12-15-rag-algo-v2.md) |
| `algo-v3` | 2026-12-16 | `be4db6d` | **`PASS`** | 核验放行 + 轮转打包 + 多跳跨文档 + Prompt v5 + 关闭思考链；`Faithfulness=0.853`、P95 `-60%` | [2026-12-16-rag-algo-v3.md](rag/2026-12-16-rag-algo-v3.md) |
| `algo-v4` | 2026-12-17 | `6939c99` | **`PASS`** | 编码/图表作用域收敛 + 单点名 8 切片 + 算式/舍入核验 + 流式合并写盘；Behavior `80.3%`、`AR=0.610`、P95 `15.28s` | [2026-12-17-rag-algo-v4.md](rag/2026-12-17-rag-algo-v4.md) |
| `algo-v5` | 2026-12-18 | `bcf3c49` | **`PASS`** | MinerU GPU 解析与行内数值规整 + GTX 1060 FP16/空闲卸载 + 同页拼合 + 零死锁 8 并发；`Recall@8=0.978`、`F=0.852` | [2026-12-18-rag-algo-v5.md](rag/2026-12-18-rag-algo-v5.md) |
| `algo-v6` | 2026-12-18 | `527e90f` | **`PASS`** | 算式规整与未核验数定位 + `Prompt v6` 聚焦直答 + 高编号引用前置重排；`AR=0.694`、`F=0.870`、Behavior `88.2%` | [2026-12-18-rag-algo-v6.md](rag/2026-12-18-rag-algo-v6.md) |

### Agent 智能调研线

| 版本 | 日期 | 提交 | 门禁 | 关键演进与指标里程碑 | 文档 |
| --- | --- | --- | --- | --- | --- |
| `algo-v1` | 2026-12-14 | `c837456` | `FAIL` | `MissionBus` 协同 + TDQS v1.3 14 工具 + Harness 硬化；安全 `20/20`，主集因缺主体上下文 403 | [2026-12-14-agent-algo-v1.md](agents/2026-12-14-agent-algo-v1.md) |
| `algo-v2` | 2026-12-15 | `429af29` | `FAIL` | Pi 3 层下沉 + 挂架主体绑定修复；`search_documents` 零 403，`fact=51.4%`，暴露 `239` 次越权工具 | [2026-12-15-agent-algo-v2.md](agents/2026-12-15-agent-algo-v2.md) |
| `algo-v3` | 2026-12-16 | `0171467` | **`PASS`** | 最小权限 + 精确短语闸门 + 收敛前干预吸收 + Prompt v5；主集 `88.37%`、安全 `100%`、越权 `0` | [2026-12-16-agent-algo-v3.md](agents/2026-12-16-agent-algo-v3.md) |
| `algo-v4` | 2026-12-21 | `2b6fc8e` / `ef5cef4` / durable-exec | `OFFLINE PASS` | 可插拔策略与 `MemorySystem` 门面 + 两部分编排 `context_brief` + `StepArtifact` 幂等断点复用与离线重放 | [2026-12-21-agent-algo-v4.md](agents/2026-12-21-agent-algo-v4.md) |

返回统一文档总目录：[docs/README.md](../README.md)。
