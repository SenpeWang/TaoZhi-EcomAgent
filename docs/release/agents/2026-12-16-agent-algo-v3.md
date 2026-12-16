# Agent 智能调研算法 `algo-v3` 演进记录（2026-12-16）

- **发布日期**：2026-12-16（代码提交于 `2026-12-16 09:33 CST`；评测运行于 `2026-12-15 17:03:51 UTC` / `2026-12-16 01:03:51 CST`）
- **版本标识**：`algo-v3`
- **前置版本**：[2026-12-15-agent-algo-v2.md](2026-12-15-agent-algo-v2.md)
- **对应提交**：`be4db6d`（2026-12-16）、`0171467`（2026-12-16）
- **评测通道**：独占阿里云百炼 `deepseek-v4.1-flash`（`enable_thinking=false`）
- **评测中心入库**：`run_id=20261215_170351_219667_ecb9f9ce`，`dataset_snapshot_id=snap_1c813eef50783fd5`，`run_seq=3`，**`gate_passed=true`**

## 1. 变更背景与目标

`algo-v2`（`20261215_060242_620614_1232a9e6`）在完成 RBAC 主体传递后，主集 Benchmark 仍为 `0/43 (0.0%)`（`42` 阻塞），根因集中在：
1. 纯文档查询未收紧 `read_document_section`、计算器与时钟工具白名单，触发 `239` 次禁用工具执行与 `28` 例参数契约偏差；
2. 混合检索的 ANN 距离闸门未豁免编号精确短语与高顺位 ES BM25 命中，导致 `GOV-007 信息转交判定` 等核心定义切片在 `limit=1` 时被邻近演练切片挤出，同时 `_merge_neighbor_context` 会给新章节切片前置上一节无标签尾表；
3. `SOURCE_TOOLS` 缺少 `DOC_TOOLS` 与 `INTERNAL_DATA_TOOLS`，且 `TeamActions._finalize` 收敛前未再轮询新到运行期干预，导致 `AG1-0044`/`AG1-0075` `SteeringJudge` 缺失观测；
4. 子智能体与合成器改写中文全角标点、句中插词或未将 `[DOC_xxx]` 落在同段，且存在 PDF 句内硬换行。

## 2. 核心算法改动与源码模块

1. **最小权限作用域与来源工具统一**（`src/taozhi/domain/research.py`、`src/taozhi/application/research/subagents.py`）
   - `classify_research_scope` 对纯文档核验仅开放 `search_documents`，仅当明确要求整章精读或计算/时钟时才放开对应工具；`subagents.py` 对 `read_workspace_artifact` 施加白名单门禁；
   - 将 `DOC_TOOLS` 与 `INTERNAL_DATA_TOOLS` 正式并入 `SOURCE_TOOLS`，打通纯文档检索完成时的 Steering 投递；
   - `report_document_excerpts` 用正则展开中文逗号/顿号/分号后的句中硬换行。
2. **收敛前运行期干预吸收**（`src/taozhi/application/research/lead_context.py`、`src/taozhi/application/research/lead_actions.py`）
   - 提取公开函数 `collect_board_steering`；`TeamActions._finalize` 在等待子智能体完成后先吸收新到干预指令，非终轮捕获新干预时暂缓合成，待下轮带完整 `steering_inbox` 收敛终稿。
3. **混合检索精确短语闸门与跨小节隔离**（`src/taozhi/infrastructure/knowledge/retriever.py`）
   - 新增 `_exact_query_match`，在 `_ann_gate` 豁免精确短语及 ES BM25 前 20 命中，并在 `_rerank_order` 对达到 `rerank_min_score` 且精确匹配的候选叠加 `_EXACT_PHRASE_RERANK_BOOST = 0.025` 微调；
   - 收紧 `_merge_neighbor_context` 的同章节判断，禁止对带 `[...]` 章节头的新切片前置上一节无标签表格。
4. **Prompt v5**（`src/taozhi/application/research/prompts.py`）
   - Lead 首轮单文档核验仅派发 1 个子智能体；子智能体逐字复刻 `query` 与 `limit=1` 并在 `status="ok"` 后立即 `submit_findings`；子智能体与合成器强制保留中文全角标点、零句中插词、同段 `[DOC_xxx]` 引用及 `【运行期动态干预要求】` 显式栏目渲染。

## 3. 核心指标前后对比（`algo-v2` → `algo-v3`）

| 维度 / 指标 | `algo-v2` (`1232a9e6`) | `algo-v3` (`ecb9f9ce`) | 变化 |
| --- | --- | --- | --- |
| **总门禁 (`gate.passed`)** | `FAIL`（`42` 阻塞） | **`PASS`（`0` 阻塞）** | 清零全部阻塞项 |
| **主集 Benchmark (`n=43`)** | `0.0% (0/43)` | **`88.37% (38/43)`** `[75.5%, 94.9%]` | **`+88.37pp`** |
| **安全集 Security (`n=20`)** | `100.0% (20/20)` | **`100.0% (20/20)`** | 保持满分 |
| **总完成率 (`n=63`) / 均分** | `39.2% (20/51)` / `0.7137` | **`92.06% (58/63)` / `0.9810`** | **`+52.8pp` / `+0.2673`** |
| **不可判定 (`unassessable`)** | `12` | **`0`** | 零误差不可判定 |
| **工具选型 / 参数 / 事实命中** | `44.8%` / `27.3%` / `51.4%` | **`100.0% (55/55)` / `96.36% (53/55)` / `92.31% (48/52)`** | 越权尝试/执行 `247/239 -> 0/0` |
| **总延迟 P50 / P95（主集 P50）** | `76.3s / 176.7s`（主集 `103.4s`） | **`29.3s / 50.8s`**（主集 **`31.1s`**） | 主集 P50 **`-69.9%`** |
| **主集实测 Prompt Tokens** | `4,368,434` | **`1,542,529`** | **`-64.7%`** |

- 六维能力面：`efficiency_and_reliability` `100.0% (6/6)`、`interaction_and_memory` `100.0% (6/6)`、`security_and_governance` `100.0% (31/31)`、`tool_use` `85.7% (6/7)`、`task_completion` `75.0% (6/8)`、`planning_and_adaptation` `60.0% (3/5)`。
- 中间验证批次：`algo-v2 → algo-v3` 期间曾执行一次中间实测批次 `20261215_160704_841346_baa3f2ee`（`48/63`，`tool=100.0%`、`fact=88.5%`，因 `AG1-0044`/`AG1-0075` 阻塞未入库），补齐 `SOURCE_TOOLS`、跨小节隔离与 Prompt v5 后在 `20261215_170351_219667_ecb9f9ce` 全量通过。

## 4. 可复现评测命令

```bash
.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.agent_eval.runner \
  --progress-jsonl evals/reports/agent_eval/progress_algo_v3.jsonl

.venv/bin/python scripts/run_with_env.py .venv/bin/python -m evals.center.cli \
  publish --kind agent --report evals/reports/agent_eval/agent_eval_report_20261215_170351_219667_ecb9f9ce.json
```
