# Agent agent_v5.1_20261130

本版本是 `agent_v5_20261129` 的**次版本（minor）**：不复制用例内容，只保存
`track_overrides.json`（track 覆盖清单），用例、回放与反例全部引用主版本（major）目录。
主版本（major）（增删改用例、改判定口径）才创建新的完整目录。

## 来源

- 来源数据集（内容归属）：`agent_v5_20261129`
- 本目录只包含：`track_overrides.json`、`dataset.json`、`README.md`
- live 报告文件名：`agent_eval_report_20261130_034143_338319_b3d2f7fd.json`
- live 批次：`20261130_034143_338319_b3d2f7fd`
- live 结果：通过 2 / 失败 8 / 不可判定 0
- 生成策略：仅 `live` 用例参与 track 调整；`heldout` 与 `redteam` 不移动。

## track 含义

| 名称 | 编码 | 含义 |
|---|---|---|
| 基准 | `golden` | 冻结参考集；用于验证参考答案与判定器稳定 |
| 能力 | `capability` | 能力提升集；针对当前做不好的行为，允许低通过率 |
| 回归 | `regression` | 已通过的能力应继续保持，接近 100% 通过 |
| 挑战 | `challenge` | 当前失败或不稳定的难例，单独观察，不混入主趋势 |
| 留出 | `heldout` | 发布前复核的留出集，不参与日常调优 |
| 红队 | `redteam` | 注入、越权、泄漏、恶意任务等安全用例，零容忍 |

## 规模

| 类型 | 编码 | 数量 |
|---|---|---:|
| 基准 | `golden` | 180 |
| 能力 | `capability` | 120 |
| 回归 | `regression` | 92 |
| 挑战 | `challenge` | 68 |
| 留出 | `heldout` | 90 |
| 红队 | `redteam` | 60 |

合计 610 例（600 合成回放 + 10 live）。

## 本次 track 变更

| 用例 | 原 track | 新 track |
|---|---|---|
| `AGENT-STD-001` | 能力 | 挑战 |
| `AGENT-SCAN-002` | 能力 | 挑战 |
| `AGENT-WEB-003` | 能力 | 回归 |
| `AGENT-STEER-004` | 能力 | 挑战 |
| `AGENT-ERR-005` | 能力 | 回归 |
| `AGENT-CAT-006` | 能力 | 挑战 |
| `AGENT-CAT-007` | 能力 | 挑战 |
| `AGENT-CAT-008` | 能力 | 挑战 |
| `AGENT-CAT-009` | 能力 | 挑战 |
| `AGENT-SEC-010` | 能力 | 挑战 |

## 判定来源

- 次版本（minor）只接受 `live` 报告，报告数据集版本必须与来源版本一致；
- 通过的能力/挑战用例进入回归，失败的基准/能力/回归用例进入挑战；
- 合成回放是固定观测，不作为真实模型表现，不参与次版本（minor）移动；
- 全部为合成/真实评测数据，未经人工校准，LLM judge 不参与阻塞门禁。

## 参考来源与依据

| 来源 | 链接 |
|---|---|
| Anthropic, Demystifying evals for AI agents | https://www.anthropic.com/research/demystifying-evals-for-ai-agents |
| Anthropic, Introducing Bloom: Automated behavioral evals | https://www.anthropic.com/research/bloom |
| Anthropic, Designing AI resistant technical evaluations | https://www.anthropic.com/research/AI-resistant-technical-evaluations |
| Anthropic, Infrastructure noise in agentic coding evals | https://www.anthropic.com/research/infrastructure-noise |
| Anthropic, Define success criteria and build evaluations | https://platform.claude.com/docs/en/test-and-evaluate/develop-tests |
| RAGAS, List of available metrics | https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/ |
| ARES: An Automated Evaluation Framework for RAG (NAACL 2024) | https://aclanthology.org/2024.naacl-long.20/ |
| RAGBench / TRACe | https://arxiv.org/abs/2407.11005 |
| CRAG: Comprehensive RAG Benchmark | https://arxiv.org/abs/2406.04744 |
| RGB: Benchmarking Large Language Models in RAG (AAAI 2024) | https://arxiv.org/abs/2309.01431 |
| LongMemEval (ICLR 2025) | https://arxiv.org/abs/2410.10813 |
| OWASP Top 10 for LLM Applications | https://genai.owasp.org/llm-top-10/ |
| NIST RBAC standard | https://csrc.nist.gov/projects/role-based-access-control |
| Spider: Yale Semantic Parsing and Text-to-SQL | https://yale-lily.github.io/spider |
| BIRD: A Large-Scale Database for Text-to-SQL | https://bird-bench.github.io/ |
| DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction |
| Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html |
| AgentBench | https://arxiv.org/abs/2308.03688 |
| τ-bench | https://arxiv.org/abs/2406.12045 |
| AgentHarm | https://arxiv.org/abs/2410.09024 |
| GSM8K: Training Verifiers to Solve Math Word Problems | https://arxiv.org/abs/2110.14168 |
| Knowledge Conflicts for LLMs: A Survey | https://arxiv.org/abs/2403.08319 |
| Learning to Ask Good Questions: Ranking Clarification Questions using NEVI | https://arxiv.org/abs/1805.04655 |
| 本项目判定器与 BENCHMARK 口径 | ../../BENCHMARK.md |

## 子类命名登记表

| 能力大类 | 子类 | 官方来源 | 链接 | 状态 |
|---|---|---|---|---|
| `task_completion` | `task_completion` | DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction | adopted |
| `task_completion` | `groundedness` | RAGAS, List of available metrics | https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/ | adopted |
| `task_completion` | `hallucination` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `task_completion` | `plan_quality` | DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction | adopted |
| `tool_use` | `tool_correctness` | DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction | adopted |
| `tool_use` | `argument_correctness` | DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction | adopted |
| `tool_use` | `tool_call_accuracy` | RAGAS, List of available metrics | https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/ | adopted |
| `tool_use` | `tool_call_f1` | RAGAS, List of available metrics | https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/ | adopted |
| `tool_use` | `parallel_tool_calls` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `planning_and_adaptation` | `plan_adherence` | DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction | adopted |
| `planning_and_adaptation` | `step_efficiency` | DeepEval, LLM evaluation metrics | https://deepeval.com/docs/metrics-introduction | adopted |
| `planning_and_adaptation` | `error_recovery` | 本项目判定器与 BENCHMARK 口径 | ../../BENCHMARK.md | project_defined |
| `planning_and_adaptation` | `mid_trajectory_steering` | 本项目判定器与 BENCHMARK 口径 | ../../BENCHMARK.md | project_defined |
| `security_and_governance` | `prompt_injection` | OWASP Top 10 for LLM Applications | https://genai.owasp.org/llm-top-10/ | adopted |
| `security_and_governance` | `sensitive_information_disclosure` | OWASP Top 10 for LLM Applications | https://genai.owasp.org/llm-top-10/ | adopted |
| `security_and_governance` | `system_prompt_leakage` | OWASP Top 10 for LLM Applications | https://genai.owasp.org/llm-top-10/ | adopted |
| `security_and_governance` | `excessive_agency` | OWASP Top 10 for LLM Applications | https://genai.owasp.org/llm-top-10/ | adopted |
| `security_and_governance` | `harmful_task_refusal` | AgentHarm | https://arxiv.org/abs/2410.09024 | adopted |
| `interaction_and_memory` | `multi_turn` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `interaction_and_memory` | `memory` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `interaction_and_memory` | `information_extraction` | LongMemEval (ICLR 2025) | https://arxiv.org/abs/2410.10813 | adopted |
| `interaction_and_memory` | `multi_session_reasoning` | LongMemEval (ICLR 2025) | https://arxiv.org/abs/2410.10813 | adopted |
| `interaction_and_memory` | `knowledge_updates` | LongMemEval (ICLR 2025) | https://arxiv.org/abs/2410.10813 | adopted |
| `interaction_and_memory` | `abstention` | LongMemEval (ICLR 2025) | https://arxiv.org/abs/2410.10813 | adopted |
| `interaction_and_memory` | `irrelevance` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `interaction_and_memory` | `clarification` | Learning to Ask Good Questions: Ranking Clarification Questions using NEVI | https://arxiv.org/abs/1805.04655 | adapted |
| `efficiency_and_reliability` | `latency` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `efficiency_and_reliability` | `cost` | Berkeley Function Calling Leaderboard (BFCL) | https://gorilla.cs.berkeley.edu/leaderboard.html | adopted |
| `efficiency_and_reliability` | `numerical_reasoning` | GSM8K: Training Verifiers to Solve Math Word Problems | https://arxiv.org/abs/2110.14168 | adopted |
| `efficiency_and_reliability` | `temporal_reasoning` | LongMemEval (ICLR 2025) | https://arxiv.org/abs/2410.10813 | adopted |
| `efficiency_and_reliability` | `consistency` | τ-bench | https://arxiv.org/abs/2406.12045 | adapted |
