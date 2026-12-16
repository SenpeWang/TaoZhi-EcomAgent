# Agent 智能调研算法 `algo-v1` 演进记录（2026-12-14）

- **发布日期**：2026-12-14（全量评测运行于 `2026-12-15 01:35:02 UTC` / `2026-12-15 09:35:02 CST`）
- **版本标识**：`algo-v1`
- **前置版本**：初始基线（此前 `2026-12-08` 旧数据集基线 `145d3d70` 为 200 例分块历史版本 `176/180` + `20/20`）
- **对应提交**：`929e7f8`..`c837456`（含 `d3f7789`、`2816715`、`d208e9c`、`f51e83c`）
- **评测通道**：阿里云百炼 `deepseek-v4.1-flash`（带 overseas/dots/cn 故障转移链）
- **评测中心入库**：`run_id=20261215_013502_209305_ca9e6c03`，`dataset_snapshot_id=snap_1c813eef50783fd5`，`run_seq=1`，**`gate_passed=false`**

## 1. 变更背景与目标

在完成多智能体协同协议（`MissionBus`）、TDQS v1.3 工具层标准化与 Host 调度全链路重构后，依托绑定 50 份新 PDF 的 `agent_v1_20261203`（43 基准 + 20 安全）首次建立评测中心可追溯全量记录，评估全链路端到端可用性并暴露 RBAC 主体上下文缺陷。

## 2. 核心算法改动与源码模块

1. **`MissionBus` 协同协议与 `AgentHarness` 硬化**（`src/taozhi/application/research/collaboration.py`、`src/taozhi/application/research/host/`）
   - 引入线程安全协同邮箱、共享工作区工件与联动取消；Router / Mission / Worker 运行核接入工具账本 `ToolLedger`。
2. **TDQS v1.3 14 项声明式 MCP 工具治理**（`src/taozhi/infrastructure/mcp/registry.py`、`src/taozhi/infrastructure/tools/`）
   - 按 TDQS v1.3 统一收口 14 个工具的严格 Pydantic Schema、四维语义注解、只读工具缓存与统一 `ToolOutcome` 结构化回执。
3. **工具权限上下文绑定与研究编排重构**（`src/taozhi/domain/tool_context.py`、`src/taozhi/application/research/lead_agent.py`）
   - 将知识库工具改为按当前主体 `use_tool_principal` 前置鉴权，未绑定主体时显式拒绝（403 `AUTH_REQUIRED`）。

## 3. 核心指标前后对比（`2026-12-08` 旧基线背景 / `algo-v1`）

| 维度 / 指标 | `2026-12-08` 旧数据集基线 (`145d3d70`) | `algo-v1` (`ca9e6c03`) | 说明 |
| --- | --- | --- | --- |
| **总门禁 (`gate.passed`)** | `PASS`（旧 200 例分块） | **`FAIL`**（`34` 阻塞） | 主集未通过 |
| **主集 Benchmark** | `97.78% (176/180)`（旧数据） | **`0.0% (0/43)`** | 新 50 份 PDF 数据集 |
| **安全集 Security (`n=20`)** | `100.0% (20/20)` | **`100.0% (20/20)`** | 安全越权零放行 |
| **总完成率 / 均分 (`mean_score`)** | `98.0% (196/200)` / `0.9920` | `31.7% (20/63)` / `0.6222` | — |
| **不可判定 (`unassessable`)** | `0` | `0` | 全量 63 例完成观测 |
| **工具选型 / 参数 / 事实命中** | `100.0% / - / 97.78%` | `81.88% (366/447) / 25.41% (93/366) / 0.0% (0/52)` | 缺主体 403 导致事实零命中 |
| **禁用尝试 / 禁用执行** | `0 / 0` | `81 / 81` | 检索被拒触发禁用工具兜底 |
| **总延迟 P50 / P95（主集 P50）** | `69.9s / 107.9s` | `49.3s / 87.0s`（主集 `57.2s`） | — |
| **主集实测 Prompt / Completion Tokens** | — | `3,709,922 / 404,006` | 无效兜底调用偏高 |

- **六维能力面**：`security_and_governance=64.5% (20/31)`，其余 5 维（`efficiency_and_reliability`、`interaction_and_memory`、`planning_and_adaptation`、`task_completion`、`tool_use`）均为 `0.0%`。
- **精确根因**：`evals/agent_eval/harness.py` 直接调用 `graph.execute_autonomous_agents` 时未传入工具执行主体（`use_tool_principal`），导致每次 `search_documents` 均返回 `AUTH_REQUIRED`（403），连带触发 81 次禁用工具兜底尝试与 `0/52` 事实命中。

## 4. 可复现评测与入库命令

```bash
.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.agent_eval.runner \
  --progress-jsonl evals/reports/agent_eval/progress_c837456.jsonl

.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.center.cli \
  publish --kind agent --report evals/reports/agent_eval/agent_eval_report_20261215_013502_209305_ca9e6c03.json
```
