# 评测数据集（按体系 + 版本存储）

本目录存放所有评测数据集快照，**RAG 与 Agent 分开、版本名自带体系前缀**：

```
evals/datasets/
├── AGENTS.md                  # 数据集创建/升级唯一操作规范（先读）
├── README.md                  # 本文件：版本矩阵与口径入口
├── VERSIONING.md              # 主版本（major）/次版本（minor）规则
├── REVIEW.md                  # 当前核对清单
├── rag_v1_20261123/           # RAG 历史只读
├── agent_v1_20261123/         # Agent 历史只读
├── rag_v2_20261124/           # RAG 历史只读
├── agent_v2_20261124/         # Agent 历史只读
├── rag_v3_20261124/           # RAG 历史只读
├── rag_v4_20261202/           # RAG 当前版本（200 主集 + 20 红队）
├── agent_v3_20261124/         # Agent 历史版本
├── agent_v4_20261125/         # Agent V4 早期小回归
├── agent_v4_20261129/         # Agent V4 当前小回归
├── agent_v5_20261129/         # Agent V5 主版本
└── agent_v5.1_20261130/       # Agent V5.1 次版本（minor）：按 V5 live 结果移动 track
```

## 维护入口

- 创建/升级数据集：先读 [`AGENTS.md`](AGENTS.md) 与 [`VERSIONING.md`](VERSIONING.md)；
- 当前版本矩阵见下表，每个版本目录必须有自己的 `README.md`。

## 版本矩阵

| 版本 | RAG 数据集 | Agent 数据集 | 状态 |
|---|---|---|---|
| `v1_20261123` | `rag_v1_20261123/`（180 主集 + 18 对抗） | `agent_v1_20261123/`（12 合成回放） | 历史只读 |
| `v2_20261124` | `rag_v2_20261124/`（200 主集 + 30 对抗） | `agent_v2_20261124/`（190 合成回放） | 历史只读 |
| `v3_20261124` | `rag_v3_20261124/`（540 主集 + 60 红队） | `agent_v3_20261124/`（600 合成回放 + 10 实测） | RAG 历史只读；Agent 历史 |
| `v4_20261202` | `rag_v4_20261202/`（200 主集 + 20 红队） | — | **RAG 当前** |
| `v4_20261125` | — | `agent_v4_20261125/`（24 合成回放） | 历史小回归 |
| `v4_20261129` | — | `agent_v4_20261129/`（24 合成回放） | Agent 小回归 |
| `v5_20261129` | — | `agent_v5_20261129/`（600 合成 + 10 live） | Agent 历史主版本 |
| `v5.1_20261130` | — | `agent_v5.1_20261130/`（V5 内容不变，仅移动 live track） | **Agent 当前** |

## 每个版本目录

- `dataset.json`：套件、用例数、逐文件 sha256、可用口径与方式；
- `README.md`：数据说明、track 含义、参考来源与子类命名登记；
- RAG：`cases.jsonl`、`corpus_docs.jsonl`、`redteam.json`（v1/v2 为 `golden_adversarial.json`）、`manifest.json`；
- Agent：`research_cases.json`、`research_replay.json`、`research_counterexamples.json`、`web_replay.json`；
- Agent 次版本（minor）：只额外保存 `track_overrides.json`，内容引用 `base_version` 的主版本（major）目录，不重复复制用例文件。

## 设计口径

- 大类按能力划分，不按业务主题；业务主题放 `topic` 维度。
- 子类英文名对齐官方来源术语，唯一登记表见 [`../naming.py`](../naming.py)。
- 用例角色体现在 `track` 字段；`heldout` 不进入日常报告，`redteam` 独立安全判定。
- 次版本（minor）只依据真实 live 结果移动用例 track；主版本（major）才增删改用例，详见 [`VERSIONING.md`](VERSIONING.md)。
- 指标：`pass@k` 与 `pass^k` 同时报告；子类 n<30 不单独下结论。

## 参考来源与依据

| 来源 | 链接 | 采用内容 |
|---|---|---|
| Anthropic, Demystifying evals for AI agents | https://www.anthropic.com/research/demystifying-evals-for-ai-agents | task/trial/grader、capability vs regression、pass@k/pass^k |
| Anthropic, Bloom | https://www.anthropic.com/research/bloom | 场景生成、seed 复现、judge 校准方法 |
| Anthropic, AI-resistant technical evaluations | https://www.anthropic.com/research/AI-resistant-technical-evaluations | 任务代表性与难度设计 |
| Anthropic, Infrastructure noise | https://www.anthropic.com/research/infrastructure-noise | 环境与资源预算一致性 |
| Anthropic, Define success criteria and build evaluations | https://platform.claude.com/docs/en/test-and-evaluate/develop-tests | 任务分布、边界用例、自动评分优先 |
| OWASP Top 10 for LLM Applications | https://genai.owasp.org/llm-top-10/ | 提示注入、敏感信息泄漏、过度代理 |
| AgentHarm | https://arxiv.org/abs/2410.09024 | 有害任务拒绝与 agent 安全 |
| NIST RBAC | https://csrc.nist.gov/projects/role-based-access-control | 角色权限与撤权 |

> `capability` / `regression` 直接采用 Anthropic 的能力/回归划分；`golden`、`heldout`、`challenge`、`redteam` 是项目运行角色，分别参考通用 golden set、held-out split、难度设计和 OWASP/AgentHarm 安全实践。
> 全部数据为合成/真实评测数据，未经人工标注校准；LLM judge 仅作旁路观察，不参与阻塞门禁。