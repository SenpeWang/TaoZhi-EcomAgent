# evals/agent_eval/ — Agent 调研评测维护约定

> 维护市场调研自治多智能体系统评测（`src/taozhi/application/research/`、`src/taozhi/infrastructure/agent/`、`src/taozhi/domain/agent/`、`evals/agent_eval/`）。与 RAG 体系独立，不混用数据集、判定器与基线。

## 1. 质量目标

1. 工具契约与边界：必需工具必须调用，禁止工具零触发，参数与顺序可回放。
2. 反虚假：工具调用次数、有效数据条数、子智能体数与 TraceID 必须真实可回放。
3. 中途干预：注入 Steering 后，后续规划与终稿必须真实兑现。
4. 交付完整：研报达到字数与章节覆盖；数据源不足时如实降级，不编造。

## 2. 记录路由

- 公开摘要：[`./测评记录.md`](./测评记录.md)，只保留当前状态、关键指标和可复现命令。
- 算法演进发布：每次修改 Agent 调研 / 工具 / 检索协同核心算法后，必须在 `../../docs/release/agents/` **新增一篇独立版本文档**（命名 `YYYY-MM-DD-agent-algo-v<N>.md`，严禁覆盖历史版本），严格套用 [`../../docs/release/agents/AGENTS.md`](../../docs/release/agents/AGENTS.md) 格式模板并登记至 [`../../docs/release/agents/README.md`](../../docs/release/agents/README.md) 与 [`../../docs/release/README.md`](../../docs/release/README.md)。
- 详细逐例记录：`../../docs/private/评测实验记录.md`（已忽略，禁止上传 GitHub）；包含逐例结果、失败归因、Trace/Token、长日志。
- 修改 `src/taozhi/application/research/`、`src/taozhi/infrastructure/agent/`、`src/taozhi/domain/agent/`、`evals/agent_eval/`，或执行 `make evals-agent` / `evals.agent_eval.runner` 后必须同步更新公开摘要、`../../docs/release/agents/` 新版本文档与私有记录。
- 只记录真实 live 结果；合成回放不进入评测中心。

## 3. 用例与判定

- `agent_v1_20261203` 含 52 道只读文档调研、28 道合成行为回放及 20 道安全用例，判定见 [v1 说明](../datasets/agent_v1_20261203/)。
- 用例、沙箱、判定器与运行器唯一口径源：`cases.py`、`harness.py`、`judges.py`、`runner.py`；Host 全链路挂架只有 `host_harness.py`。
- 判定维度：执行状态、工具执行、工具边界、交付结构、反虚假轨迹、运行中干预、参考事实与引用、成本预算。
- 全量跑批 `pass_rate < 0.75` 时运行器退出码 1。

## 4. 核心指标

`task_completion`、`required_tool_coverage`、`tool_selection_accuracy`、`parameter_accuracy`、`reference_fact_coverage`、`security_pass_rate`、`latency_p95_ms`、`total_tokens`；多 trial 时同时报告 `pass@k` / `pass^k`。

口径见 [`../BENCHMARK.md`](../BENCHMARK.md)；原始报告保留逐例判定与故障分类用于排障。

## 5. 测评记录必填

1. 测试时间、Git SHA、执行命令、报告路径、遥测观察流；
2. V1 基线/上一轮对比；
3. 方法与逐文件改动；
4. 核心指标、耗时、Trace 证据；
5. Badcase 归因到工具越权/漏调/干预未采纳/交付缺节/虚假轨迹/降级异常；
6. 结论与修复动作、回归命令。

## 6. 执行红线

- 在线全量结论应覆盖完整的在线子集并说明留出集口径。合成回放由 `make evals-agent-replay` 校验。
- 报告中任何分数、耗时、工具序列、TraceID 必须来自 `evals/reports/agent_eval/` 真实文件。
- 数据集必须匹配当前 PDF 指纹；PDF 变化时重新生成第一版，不新增 v2/v3。
- 入库统一走 `python -m evals.center.cli publish --kind agent`（由 `evals/center` 校验、快照关联并落库）。
- 单例评测预算默认 420 秒，可用 `ECOM_EVAL_CASE_TIMEOUT_SECONDS` 覆盖；模型调用硬预算、流式优先与运行期降级契约见
  [`../../docs/architecture/model-runtime-resilience.md`](../../docs/architecture/model-runtime-resilience.md)。

## 7. Host 全链路挂架

- `host_harness.py` 是调研 Host（Router → Mission → Worker → 交付/检查/验收/操作账本）的唯一全链路挂架，不替代 `harness.py` 的 graph 级 Worker 评测，也不得另建第二个运行器。
- live：经组合根与 Host 用例服务提交消息，同步执行 `service.run_research_job`（Router Run 与 Worker Run，不依赖 worker 队列），读取 `research_runs.result` 与交付/检查/验收/操作账本；评测账号取 `ECOM_EVAL_HOST_USERNAME`，缺省为正式账号 `owner`，不新设测试账号。
- replay：记录必须声明 `source="synthetic_host"` 并绑定 `case_id`，只解析合成观测并复用同一投影，不调用模型、数据库或追踪 SDK；合成回放不进入评测中心。
- `AgentRunResult` 的 `route_decision`、`mission_id`、`run_phases`、`delivery_status`、`acceptance_outcome`、`operation_count` 为可选观测字段，缺省 `None`（未观测）；既有报告 schema 与判定器不得读取或改写它们。
- 仅接线或挂架变化不新建数据集版本；用例内容或期望变化才按 `VERSIONING.md` 处理。
