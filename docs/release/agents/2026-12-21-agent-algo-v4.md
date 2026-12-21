# Agent 智能调研算法 `algo-v4` 演进记录（2026-12-21）

- **发布日期**：2026-12-21
- **版本标识**：`algo-v4`
- **前置版本**：[2026-12-16-agent-algo-v3.md](2026-12-16-agent-algo-v3.md)
- **对应提交**：`2b6fc8e`、`ef5cef4` 与本次两部分编排/持久化执行提交
- **评测通道**：离线单元测试与确定性重放验证（本版聚焦多智能体策略解耦、统一记忆门面、两部分编排与持久化步骤工件，未改动冻结的 `RESEARCH_PROMPTS v5` 文本与工具作用域判定逻辑；在线全量跑批留待下一轮模型对比评测）
- **评测中心入库**：`-`（本版为架构与运行时持久化升级，离线单测与门禁全绿，未新跑在线评测中心批次）

## 1. 变更背景与目标

在 `algo-v3` 达到全量门禁 `PASS`（主集 `88.37%`、安全集 `100%`、越权 `0`）后，多智能体调研子系统在企业级长程任务场景下仍存在三项工程短板：
1. 上下文压缩、证据投影、研报合成与记忆访问在应用层紧耦合，替换单个策略或记忆后端需要修改多处编排节点；
2. Lead（初始化智能体）与 Execution 子智能体之间缺少专用的压缩上下文简报字段，易在多轮派发时重复探索或导致子智能体上下文膨胀；
3. 子智能体运行结果虽写入 `research_subtasks`，但缺少确定性步骤签名与可复用的原子步骤工件（`StepArtifact`），发生网络中断或跨 `run_version` 重试时会重复消耗工具与大模型预算，且缺少离线确定性重放验证能力。

本版目标：完成可插拔策略与统一 `MemorySystem` 门面解耦，并落地**两部分编排（Two-Part Orchestration）**与**持久化执行（Durable Execution）**。

## 2. 核心算法改动与源码模块

1. **多智能体可插拔策略与统一记忆门面**（`src/taozhi/domain/interfaces/agent_runtime.py`、`src/taozhi/domain/interfaces/memory.py`、`src/taozhi/application/memory/system.py`、`src/taozhi/application/research/strategies.py`）
   - 将调研上下文压缩（`BudgetResearchContextCompressor`）、证据审计投影（`DefaultEvidenceProjector`）与研报合成（`StructuredReportSynthesizer`）抽象为独立可替换协议；
   - 收口全部记忆读写至 `MemorySystem`（`DefaultMemorySystem`），消除 `application/research/` 对记忆子模块的直接耦合。
2. **两部分编排压缩上下文通道**（`src/taozhi/domain/research.py`、`src/taozhi/application/research/schemas.py`、`src/taozhi/application/research/lead_actions.py`、`src/taozhi/application/research/orchestration.py`、`src/taozhi/application/research/subagents.py`）
   - 在 `LeadSubtaskSchema` 与 `SubagentTaskSpec` 新增 `context_brief` 字段，通过原生 tool JSON Schema 暴露给 Lead，并贯穿领域授权、任务序列化/反序列化、任务板落库与子智能体工作提示词注入。
3. **步骤签名、步骤工件持久化与跨版本零消耗复用**（`src/taozhi/domain/research.py`、`src/taozhi/infrastructure/persistence/research_task_repo.py`、`src/taozhi/application/research/task_board.py`、`src/taozhi/application/research/subagents.py`）
   - 新增确定性 SHA-256 `step_signature(...)` 与不可变值对象 `StepArtifact`；
   - `research_task_repo.find_completed_artifact` 与 `TaskBoard.find_completed_artifact` 支持按步骤签名跨 `run_version` 检索已完成工件；
   - `subagent_worker_node` 正常完成后将 `StepArtifact` 落盘至 `research_subtasks.result["step_artifact"]`，重试/续跑命中同签名已完成工件时直接复用证据与审计跃迁，**零 LLM 调用、零工具调用**跳过重复计算。
4. **离线确定性重放验证**（`src/taozhi/application/research/strategies.py`、`tests/test_durable_execution.py`）
   - 新增 `replay_step_artifacts(keyword, artifacts, *, synthesizer=None)`，基于持久化步骤工件离线输出结构化 `evidence_payload`、降级汇总报告与内容 `sha256` 校验摘要。

## 3. 核心指标前后对比（`algo-v3` → `algo-v4`）

| 维度 / 指标 | `algo-v3` (`ecb9f9ce`) | `algo-v4`（本次架构与持久化升级） | 变化 |
| --- | --- | --- | --- |
| **总门禁 (`gate.passed`)** | `PASS`（`0` 阻塞） | `-`（未重跑在线全量批次；离线单测 86 passed） | 保持基线契约 |
| **主集 Benchmark (`n=43`)** | `88.37% (38/43)` `[75.5%, 94.9%]` | `-`（未重跑在线批次） | `-` |
| **安全集 Security (`n=20`)** | `100.0% (20/20)` | `-`（未重跑在线批次） | `-` |
| **总完成率 (`n=63`) / 均分 (`mean_score`)** | `92.06% (58/63)` / `0.9810` | `-`（未重跑在线批次） | `-` |
| **不可判定 (`unassessable`)** | `0` | `-`（未重跑在线批次） | `-` |
| **工具选型 / 参数 / 事实命中** | `100.0%` / `96.36%` / `92.31%` | `-`（未重跑在线批次） | `-` |
| **禁用尝试 / 禁用执行** | `0` / `0` | `-`（未重跑在线批次） | `-` |
| **总延迟 P50 / P95（主集 P50）** | `29.3s / 50.8s`（主集 `31.1s`） | `-`（工件命中场景子任务耗时 `0.0s`） | 续跑跳过重复计算 |
| **主集实测 Prompt / Completion Tokens** | `1,542,529` / `-` | `-`（工件命中场景 `0` Token） | 续跑零模型消耗 |

- **六维能力面**：沿用 `algo-v3` 基准（`efficiency_and_reliability` `100.0% (6/6)`、`interaction_and_memory` `100.0% (6/6)`、`security_and_governance` `100.0% (31/31)`、`tool_use` `85.7% (6/7)`、`task_completion` `75.0% (6/8)`、`planning_and_adaptation` `60.0% (3/5)`）；本版通过 `tests/test_durable_execution.py` 验证步骤签名确定性、`context_brief` 全链路穿透、跨版本零 LLM/工具工件复用与离线重放哈希一致性。

## 4. 可复现评测与入库命令

```bash
.venv/bin/python -m pytest \
  tests/test_durable_execution.py \
  tests/test_research_domain.py \
  tests/test_ports_contracts.py \
  tests/test_layering.py \
  tests/test_prompt_catalog.py \
  evals/tests/test_agent_harness.py \
  evals/tests/test_agent_runner.py -q

.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.agent_eval.runner \
  --progress-jsonl evals/reports/agent_eval/progress_algo_v4.jsonl
```
