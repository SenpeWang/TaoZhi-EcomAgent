# docs/release/agents/ — Agent 算法演进发布模板

> 遵守 [../AGENTS.md](../AGENTS.md) 与 [evals/agent_eval/AGENTS.md](../../../evals/agent_eval/AGENTS.md)。

## 1. 触发模块

改动以下任一模块的核心策略或运行时契约并完成跑批后，须新增 `YYYY-MM-DD-agent-algo-v<N>.md`：

- `src/taozhi/application/research/`（Lead 编排、Steering、`MissionBus`、子智能体循环、证据/进度拼装、报告合成与 Prompt）
- `src/taozhi/domain/research.py`、`src/taozhi/domain/agent/`（作用域裁剪、工具集、预算与停止守卫、Harness 契约）
- `src/taozhi/infrastructure/agent/`、`src/taozhi/infrastructure/mcp/`（Turn 循环、工具账本、隔离工作区、MCP 契约）
- `src/taozhi/infrastructure/knowledge/retriever.py`、`evals/agent_eval/harness.py` 中直接影响调研检索或轨迹采集的逻辑

## 2. 标准模板（缺数据项明写 `-` 并说明原因，不得缺行）

```markdown
# Agent 智能调研算法 `algo-v<N>` 演进记录（YYYY-MM-DD）

- **发布日期**：YYYY-MM-DD
- **版本标识**：`algo-v<N>`
- **前置版本**：[YYYY-MM-DD-agent-algo-v<N-1>.md](YYYY-MM-DD-agent-algo-v<N-1>.md)
- **对应提交**：`<git_sha_or_range>`
- **评测通道**：模型通道、模型名与关键参数
- **评测中心入库**：`run_id=<id>`，`dataset_snapshot_id=<snap>`，`run_seq=<k>`，**`gate_passed=<true|false>`**

## 1. 变更背景与目标

<上一版阻塞用例、工具越权、参数或干预问题归因与本版目标。>

## 2. 核心算法改动与源码模块

1. **<改动主题>**（`<真实源码文件路径>`）
   - <改动细节>

## 3. 核心指标前后对比（`algo-v<N-1>` → `algo-v<N>`）

| 维度 / 指标 | `algo-v<N-1>` | `algo-v<N>` | 变化 |
| --- | --- | --- | --- |
| **总门禁 (`gate.passed`)** | ... | ... | ... |
| **主集 Benchmark (`n=43`)** | ... | ... | ... |
| **安全集 Security (`n=20`)** | ... | ... | ... |
| **总完成率 (`n=63`) / 均分 (`mean_score`)** | ... | ... | ... |
| **不可判定 (`unassessable`)** | ... | ... | ... |
| **工具选型 / 参数 / 事实命中** | ... | ... | ... |
| **禁用尝试 / 禁用执行** | ... | ... | ... |
| **总延迟 P50 / P95（主集 P50）** | ... | ... | ... |
| **主集实测 Prompt / Completion Tokens** | ... | ... | ... |

- **六维能力面**：`efficiency_and_reliability`、`interaction_and_memory`、`security_and_governance`、`tool_use`、`task_completion`、`planning_and_adaptation`（逐例详情存 `docs/private/评测实验记录.md`）。

## 4. 可复现评测与入库命令

```bash
<真实执行的评测与评测中心入库命令>
```
```
