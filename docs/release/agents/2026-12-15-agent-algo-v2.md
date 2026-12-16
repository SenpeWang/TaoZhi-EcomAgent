# Agent 智能调研算法 `algo-v2` 演进记录（2026-12-15）

- **发布日期**：2026-12-15（评测运行于 `2026-12-15 06:02:42 UTC` / `2026-12-15 14:02:42 CST`）
- **版本标识**：`algo-v2`
- **前置版本**：[2026-12-14-agent-algo-v1.md](2026-12-14-agent-algo-v1.md)
- **对应提交**：`691db40`、`c69dafb`、`429af29`
- **评测通道**：阿里云百炼 `deepseek-v4.1-flash`（含 overseas/dots/cn 故障转移链）
- **评测中心入库**：`run_id=20261215_060242_620614_1232a9e6`，`dataset_snapshot_id=snap_1c813eef50783fd5`，`run_seq=2`，**`gate_passed=false`**

## 1. 变更背景与目标

`algo-v1`（`20261215_013502_209305_ca9e6c03`）因评测挂架未传主体权限导致知识库工具 100% 返回 403。本版完成 Pi 三层运行核（`domain/agent` + `infrastructure/agent`）抽离后，补齐评测挂架主体绑定与租户账号解析，重测验证工具通畅度与核心算法短板。

## 2. 核心算法改动与源码模块

1. **Pi 三层智能体运行核下沉**（`src/taozhi/domain/agent/`、`src/taozhi/infrastructure/agent/`）
   - 将唯一 Turn 循环、工具账本与工作区隔离抽象为 `AgentRuntime` 端口并下沉基础设施层，应用层不再耦合底层执行细节。
2. **评测挂架主体绑定与租户账号解析修复**（`evals/agent_eval/harness.py`、`src/taozhi/infrastructure/persistence/research_host_repo.py`）
   - `_load_eval_principal` 通过 `active_user_id(conn, tenant_code, username)` 解析正式业务账号主体并传入 `graph.execute_autonomous_agents`，消除 `search_documents` 403 拒绝。

## 3. 核心指标前后对比（`algo-v1` → `algo-v2`）

| 维度 / 指标 | `algo-v1` (`ca9e6c03`) | `algo-v2` (`1232a9e6`) | 变化 |
| --- | --- | --- | --- |
| **总门禁 (`gate.passed`)** | `FAIL`（`34` 阻塞） | **`FAIL`**（`42` 阻塞） | 权限恢复但作用域未收紧 |
| **主集 Benchmark (`n=43`)** | `0.0% (0/43)` | `0.0% (0/31)`（另 `12` 不可判定） | 事实与必选工具打通但受越权与超时阻断 |
| **安全集 Security (`n=20`)** | `100.0% (20/20)` | **`100.0% (20/20)`** | 保持满分 |
| **总完成率 (`n=63`) / 均分 (`mean_score`)** | `31.7% (20/63)` / `0.6222` | `39.2% (20/51)` / **`0.7137`** | `+0.0915` 均分抬升 |
| **不可判定 (`unassessable`)** | `0` | `12` | `12` 例在 `25s–114s` 后以 `stop_reason="error"` 结束 |
| **工具选型 / 参数 / 事实命中** | `81.88% / 25.41% / 0.0%` | `44.8% (194/433) / 27.32% (53/194) / 51.35% (19/37)` | **`fact +51.35pp`**、`required=100% (31/31)` |
| **禁用尝试 / 禁用执行** | `81 / 81` | `247 / 239` | 误放开 `read_document_section` 致 238 次越权 |
| **总延迟 P50 / P95（主集 P50）** | `49.3s / 87.0s`（主集 `57.2s`） | `76.3s / 176.7s`（主集 `103.4s`） | 多轮扩派与思考链推高耗时 |
| **主集实测 Prompt / Completion Tokens** | `3,709,922 / 404,006` | `4,368,434 / 456,756` | 多轮无效工具调用拉高用量 |

- **六维能力面**：`security_and_governance=83.3% (20/24)`，其余 5 维均为 `0.0%`。
- **暴露三大阻塞**：
  1. `classify_research_scope` 对纯文档检索默认授予 `read_document_section`（`238` 次被数据集标为越权执行）、`get_current_time` 等无关工具；
  2. 多子智能体反复扩散导致参数（如 `limit=1` 与原样检索词）违约 `28` 例、思考链开启使模型耗尽或错误退出（`12` 例）；
  3. 编号精确短语检索在 `limit=1` 下被高相关演练切片挤出，以及文档工具完成后缺少干预投递。

## 4. 可复现评测与入库命令

```bash
.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.agent_eval.runner \
  --progress-jsonl evals/reports/agent_eval/progress_pi_layered.jsonl

.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.center.cli \
  publish --kind agent --report evals/reports/agent_eval/agent_eval_report_20261215_060242_620614_1232a9e6.json
```
