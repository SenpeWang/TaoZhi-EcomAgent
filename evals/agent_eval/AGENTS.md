# evals/agent_eval/ — Agent 调研评测维护约定

> 维护市场调研自治多智能体系统评测（`src/taozhi/application/research/`、`src/taozhi/application/agent/`、`evals/agent_eval/`）。与 RAG 体系独立，不混用数据集、判定器与基线。

## 1. 质量目标

1. 工具契约与边界：必需工具必须调用，禁止工具零触发，参数与顺序可回放。
2. 反虚假：工具调用次数、有效数据条数、子智能体数与 TraceID 必须真实可回放。
3. 中途干预：注入 Steering 后，后续规划与终稿必须真实兑现。
4. 交付完整：研报达到字数与章节覆盖；数据源不足时如实降级，不编造。

## 2. 记录路由

- 唯一记录文件：[`./测评记录.md`](./测评记录.md)。
- 修改 `src/taozhi/application/research/`、`src/taozhi/application/agent/`、`evals/agent_eval/`，或执行 `make evals-agent` / `evals.agent_eval.runner` 后必须更新记录。
- 只记录真实 live 结果；合成回放不进入评测中心。

## 3. 用例与判定

- 当前数据集：`agent_v1_20261203`，180 主集 + 20 红队，基于当前 50 份 PDF。
- 用例、沙箱、判定器与运行器唯一口径源：`cases.py`、`harness.py`、`judges.py`、`runner.py`。
- 判定维度：执行状态、工具执行、工具边界、交付结构、反虚假轨迹、运行中干预、参考事实与引用、成本预算。
- 全量跑批 `pass_rate < 0.75` 时运行器退出码 1。

## 4. 核心指标

`task_completion`、`required_tool_coverage`、`reference_fact_coverage`、`latency_p95_ms`、`total_tokens`。

口径见 [`../BENCHMARK.md`](../BENCHMARK.md)；原始报告保留逐例判定与故障分类用于排障。

## 5. 测评记录必填

1. 测试时间、Git SHA、执行命令、报告路径、遥测观察流；
2. V1 基线/上一轮对比；
3. 方法与逐文件改动；
4. 核心指标、耗时、Trace 证据；
5. Badcase 归因到工具越权/漏调/干预未采纳/交付缺节/虚假轨迹/降级异常；
6. 结论与修复动作、回归命令。

## 6. 执行红线

- 全量结论必须跑完整 `AGENT_BENCHMARK_CASES`；`--case` 只用于定位。
- 报告中任何分数、耗时、工具序列、TraceID 必须来自 `evals/reports/agent_eval/` 真实文件。
- 数据集必须匹配当前 PDF 指纹；PDF 变化时重新生成第一版，不新增 v2/v3。
- 入库统一走 `python -m evals.agent_eval.publish`（委托 `evals/center`）。