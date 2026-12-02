# 当前评测数据集核对清单

更新时间：2026-12-02

- RAG 当前版本：`rag_v4_20261202`（历史 `rag_v3_20261124` 只读）
- Agent 当前版本：`agent_v5.1_20261130`，内容引用 `agent_v5_20261129`，只保存 track 覆盖
- 维护规则：[`AGENTS.md`](AGENTS.md)、[`VERSIONING.md`](VERSIONING.md)

## 1. 规模

| 体系 | 版本 | 主集 | 红队 | live | 语料/观测 |
|---|---|---|---:|---:|---|
| RAG | `rag_v4_20261202` | 200 | 20 | 0 | 91 篇语料 |
| RAG | `rag_v3_20261124` | 540 | 60 | 0 | 91 篇语料（历史只读） |
| Agent | `agent_v5.1_20261130` | 600 合成 | 60 | 10 | 600 观测 + 600 反例 |

## 2. track 分布

### RAG V4（200 主集）

| 基准 | 能力 | 回归 | 挑战 | 留出 | 红队（独立） |
|---:|---:|---:|---:|---:|---:|
| 60 | 45 | 35 | 25 | 35 | 20 |

### RAG V3（540 主集，历史只读）

| 基准 | 能力 | 回归 | 挑战 | 留出 | 红队（独立） |
|---:|---:|---:|---:|---:|---:|
| 180 | 120 | 90 | 60 | 90 | 60 |

### Agent V5.1（610 有效用例）

| 基准 | 能力 | 回归 | 挑战 | 留出 | 红队 |
|---:|---:|---:|---:|---:|---:|
| 180 | 120 | 92 | 68 | 90 | 60 |

Agent V5.1 相对 V5 只移动 10 条 live：

- live 通过 → `regression`：`AGENT-ERR-005`、`AGENT-WEB-003`
- live 未通过 → `challenge`：其余 8 条
- 合成回放、`heldout`、`redteam` 不移动

完整变更见 [`agent_v5.1_20261130/README.md`](agent_v5.1_20261130/README.md)。

## 3. 核对项

- `dataset.json.version` 与目录名一致；
- 主版本（major）文件 sha256 与描述符一致；
- 次版本（minor） `base_version` 存在，`track_overrides.json` 引用的 case_id 必须存在；
- 次版本（minor）目录不包含用例、回放、反例大文件；
- 有效用例指纹与描述符 `content_sha256` 一致；
- README 有用途、来源、track 含义、分布、变更、参考来源与子类命名；
- `heldout` 不进日常报告，`redteam` 独立安全判定。

## 4. 核对命令

```bash
make evals-tests
make evals-center-check
make evals-agent-replay
make evals-agent-v4

# RAG 当前版本生成与比对
python -m evals.dataset.generate_v4 --out evals/datasets/rag_v4_20261202 --check

# RAG V3 历史版本快照（只读）
python -m evals.dataset.generate_v3 --out evals/datasets/rag_v3_20261124 --check

# Agent 主版本（major）生成快照（次版本（minor）不跑生成器）
python -m evals.agent_eval.generate --version v5 \
  --out evals/datasets/agent_v5_20261129 --check
```

## 5. 已知边界

- 数据均为合成/真实评测数据，未做人工标注校准；LLM judge 仅旁路观察。
- V5 live 结果 2 passed / 8 failed，门禁未通过；失败受 1688 Playwright、MCP 429、模型空输出等外部依赖影响，需修复后复测。
- V5.1 是次版本（minor），不代表模型效果提升；如需改用例内容，应创建 V6 主版本（major）。