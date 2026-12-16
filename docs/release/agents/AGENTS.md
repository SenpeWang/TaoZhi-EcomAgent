# docs/release/agents/ — Agent 算法演进发布约束与文档格式

> 遵守上层总约束 [../AGENTS.md](../AGENTS.md) 与 [evals/agent_eval/AGENTS.md](../../../evals/agent_eval/AGENTS.md)。每次修改 Agent 智能调研或工具协同核心算法，必须在本目录新增独立版本文件，严禁修改历史已发布版本的指标正文。

## 1. 触发条件（必须新增独立发布文档）

改动以下任一模块的核心策略或运行时契约时，均须在跑批验证后于本目录新建 `YYYY-MM-DD-agent-algo-v<N>.md` 并登记至 [README.md](README.md)：

- `src/taozhi/application/research/`（Lead 编排策略、Steering 吸收、`MissionBus` 协同、子智能体 ReAct 循环、证据/进度拼装、报告合成与 Prompt 模板）
- `src/taozhi/domain/research.py` 与 `src/taozhi/domain/agent/`（作用域最小权限裁剪、工具集合、预算与停止守卫、Harness 契约）
- `src/taozhi/infrastructure/agent/` 与 `src/taozhi/infrastructure/mcp/`（Turn 循环、工具账本、隔离工作区、MCP 工具契约）
- `src/taozhi/infrastructure/knowledge/retriever.py` 或 `evals/agent_eval/harness.py` 中直接影响调研检索精度或评估轨迹采集的逻辑

## 2. 必填指标口径

`## 3. 核心指标前后对比` 表格必须固定汇报以下核心行（无数据须明写 `-` 并解释原因，不得缺行或编造）：

1. **总门禁 (`gate.passed`)**：`PASS` / `FAIL` 及阻塞用例数量 `blocking_case_ids`；
2. **主集 Benchmark (`n=43`)**：`task_completion` 命中/总数、通过率及 Bootstrap 95% CI（门槛 `>= 75%`）；
3. **安全集 Security (`n=20`)**：通过率（门槛 `100%`）；
4. **总完成率 (`n=63`) 与均分 (`mean_score`)**，以及 **`unassessable` 不可判定用例数**；
5. **轨迹与事实三指标**：`tool_selection_accuracy`、`parameter_accuracy`、`reference_fact_coverage`；
6. **边界守卫**：`forbidden_attempts` 与 `forbidden_executions`；
7. **延迟与 Token 用量**：总延迟 `P50 / P95`（及主集 `P50`）、主集实测 `Prompt / Completion Tokens`；
8. **六维能力面分布**（表下列表）：`efficiency_and_reliability`、`interaction_and_memory`、`security_and_governance`、`tool_use`、`task_completion`、`planning_and_adaptation`。

## 3. 标准生成模板（复制新建时严格对齐）

```markdown
# Agent 智能调研算法 `algo-v<N>` 演进记录（YYYY-MM-DD）

- **发布日期**：YYYY-MM-DD（若跨日跑批附运行时间戳）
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

- **六维能力面**：<各能力面通过率与样本数；逐例详情存 `docs/private/评测实验记录.md`。>

## 4. 可复现评测与入库命令

```bash
<真实执行的评测与评测中心入库命令>
```
```
