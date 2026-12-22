# evals/agent_eval/ — Agent 调研评测维护约定

> 维护市场调研多智能体评测，与 RAG 体系独立，不混用数据集、判定器与基线。当前版本：`agent_v1_20261203`（详见 [v1 说明](../datasets/agent_v1_20261203/)）。

## 1. 质量目标与唯一口径

- 工具契约与边界（必需工具调用、禁止工具零触发）、反虚假轨迹可回放、Steering 中途干预真实兑现、交付结构完整且数据不足时如实降级。
- 用例、沙箱、判定器与运行器唯一口径源：`cases.py`、`harness.py`、`judges.py`、`runner.py`；全量跑批 `pass_rate < 0.75` 退出码 1；核心指标口径见 [../BENCHMARK.md](../BENCHMARK.md)。

## 2. 记录路由与必填项

- 公开摘要：[测评记录.md](测评记录.md)；算法演进发布按 [../../docs/release/agents/AGENTS.md](../../docs/release/agents/AGENTS.md) 新增独立版本文档；逐例明细与 Trace 仅写 `docs/private/评测实验记录.md`。
- 修改调研核心源码或运行 `make evals-agent` 后，须同步更新公开摘要、发布文档与私有记录；只记录真实 `live` 结果。
- 测评记录必填：测试时间、Git SHA、执行命令、报告路径与遥测观察流；V1/上一轮对比；方法与逐文件改动；核心指标/耗时/Trace；Badcase 归因（工具越权/漏调/干预未采纳/交付缺节/虚假轨迹/降级异常）；结论与回归命令。

## 3. 执行红线

- 报告数字、工具序列与 TraceID 必须来自 `evals/reports/agent_eval/` 真实文件；在线结论应覆盖完整在线子集并说明留出集口径。
- 入库统一走 `python -m evals.center.cli publish --kind agent`；合成回放不进入评测中心。
- 单例预算默认 420s（`ECOM_EVAL_CASE_TIMEOUT_SECONDS` 覆盖）；模型调用硬预算与运行期降级契约见 [../../docs/architecture/model-runtime-resilience.md](../../docs/architecture/model-runtime-resilience.md)。

## 4. Host 全链路挂架

- `host_harness.py` 是调研 Host（Router → Mission → Worker → 交付/检查/验收/操作账本）的唯一全链路挂架，不替代 `harness.py`，不得另建第二个运行器。
- live 模式同步执行 `service.run_research_job`，默认正式账号 `owner`（`ECOM_EVAL_HOST_USERNAME` 覆盖）；replay 模式必须声明 `source="synthetic_host"` 并绑定 `case_id`，不调用模型、数据库或追踪 SDK。
- `AgentRunResult` 的 `route_decision`、`mission_id`、`run_phases`、`delivery_status`、`acceptance_outcome`、`operation_count` 为可选观测字段（缺省 `None`），既有报告 schema 与判定器不得改写。
- 仅接线或挂架变化不新建数据集版本。
