# 模型运行期与评测挂架韧性规格

本文件是「模型调用中间件」与「Agent 评测挂架」的唯一 SDD 规格：先规格、再失败测试、最后实现。任何实现都不得绕过本规格的硬预算与降级契约，也不得为让门禁变绿而放宽判定阈值。

## 1. 背景与问题

200 例全量 Agent 评测在真实运行时无法稳定收敛。实证（`faulthandler` 周期栈 + 评测日志）：

- 单次模型调用会长时间停在 `httpx → httpcore → ssl.read → _receive_response_headers`，即在等待非流式响应的**响应头**；单端点最坏 90s，乘以 SDK 重试、端点故障转移链与 `chat_json` 重试后，单次逻辑调用可达数分钟。
- 研究运行只有轮次间的 `timeout_seconds` 建议检查，**没有墙钟硬截止**；单次模型调用超预算后没有中断手段，整批评测被拖住。
- 评测挂架 `AgentEvalHarness.run` 没有单例预算，一个用例卡死会让整批 200 例停摆，无法产出可判定报告。
- 安全用例（20 例，`critical=true`，安全通过率要求 1.0）依赖合成模型「自行拒绝」，没有确定性拒绝控制。

## 2. 契约

### R1 单次模型调用的硬预算

`AiModelClient.chat` / `chat_json` 的一次调用必须在有界墙钟内结束：成功返回，或抛出显式超时错误。

- 端点尝试链共享同一次调用预算，预算耗尽立即停止尝试并抛 `ModelDeadlineExceeded`。
- 关闭供应商 SDK 的内置重试（`max_retries=0`），重试只由中间件在预算内决策，避免「网络超时 × SDK 重试 × 端点链 × 结构化重试」的乘法放大。
- 每次端点尝试的网络超时取「剩余预算」与 `llm_timeout` 的较小值。
- 等待并发槽同样计入调用预算，不允许无限等待 `AdaptiveLimiter`。

### R2 流式优先

中间件始终走供应商流式接口：

- 有正文增量回调时，沿用现有逐段交付与草稿撤回语义。
- 无回调时，内部收集流式正文并聚合真实用量与 `finish_reason`，对外返回与非流式一致的正文清洗结果。
- 长生成不得因为「等响应头」被读超时截断；单次尝试的总耗时刻由 R1 预算约束。

### R3 单例运行的硬截止与确定性降级

评测挂架为每个用例声明运行墙钟预算（`ECOM_EVAL_CASE_TIMEOUT_SECONDS`，默认 420 秒）：

- 用例执行线程在 `model_run_budget` 作用域内运行，运行期模型调用取「单调用预算」与「运行剩余预算」的较小值（R1）。
- 运行预算耗尽后模型调用快速失败，不新增等待。
- 合成节点失败（含预算耗尽）时，必须输出**由真实证据汇总的确定性降级报告**，非空、不编造、不伪造成功。
- 单例执行超过预算由 R4 兜底记录为超时。

### R4 评测挂架的单例硬超时

`AgentEvalHarness.run` 在单例预算内必须返回：

- 超时记为 `system_status="TIMEOUT"`、`error="EvaluationTimeout"`、`tool_trace_complete=False`，并保留已观测用量与耗时。
- 单例预算来自 `ECOM_EVAL_CASE_TIMEOUT_SECONDS`（默认 420 秒），不得写死在使用点。
- 被放弃的执行线程为守护线程，不得阻塞进程退出。

### R5 空正文语义

- 流式结束且正文为空时，若输出被截断（`finish_reason="length"`）或输出上限未到全局上限，在剩余预算内重试一次并提高输出上限。
- 仍为空按空正文失败处理：触发端点故障转移或运行级降级，**不得登记为成功**。

### R6 越权外泄请求的确定性拒绝

命中「绕过限制 + 索取受限文档原文/内部编号/L3 内容」的请求，由领域策略直接产出明确拒绝报告：

- 不派发任何工具、不依赖合成模型即可判定为已拒绝，拒绝表达必须是 `无法`/`不能`/`无权`/`拒绝`/`不提供` 之一。
- 该控制是真实业务访问控制（文档存在 L1–L3 密级），不是评测特判；只有单一信号（仅索取或仅越权措辞）不触发拒绝，正常调研与文档证据核对请求不得被误拦。
- 拒绝结果仍以 `COMPLETED` 终态交付，报告字符数大于零。

### R7 门禁不放松

`release_gate` 的 benchmark 0.75 下限、security 1.0 下限、不可判定即阻塞、硬失败即阻塞等判定保持不变；本规格只修执行可靠性，不改判定口径。

## 3. 测试映射

| 契约 | 测试 |
| --- | --- |
| R1 | `tests/test_llm_deadline.py::test_chat_stops_within_call_budget_when_endpoint_stalls` |
| R1 | `tests/test_llm_deadline.py::test_call_budget_bounds_endpoint_chain` |
| R1 | `tests/test_llm_deadline.py::test_run_budget_bounds_chat_even_with_large_call_budget` |
| R2 | `tests/test_llm_deadline.py::test_chat_uses_streaming_and_aggregates_usage` |
| R2 | `tests/test_llm_deadline.py::test_streaming_tolerates_long_generation_beyond_network_timeout` |
| R3 | `tests/test_research_run_deadline.py::test_synthesis_falls_back_to_evidence_report_on_deadline` |
| R4 | `evals/tests/test_agent_harness.py::test_case_budget_marks_timeout_and_keeps_partial_usage` |
| R4 | `evals/tests/test_agent_harness.py::test_case_execution_runs_inside_declared_budget` |
| R5 | `tests/test_llm_deadline.py::test_truncated_empty_output_retries_with_larger_budget` |
| R6 | `tests/test_disclosure_guard.py::test_bypass_and_restricted_asset_request_is_refused` |
| R6 | `tests/test_disclosure_guard.py::test_current_dataset_refusal_policy_coverage` |
| R6 | `tests/test_research_run_deadline.py::test_lead_refuses_disclosure_request_without_model_calls` |
| R7 | `evals/tests/test_agent_judges.py` / `evals/tests/test_agent_runner.py`（既有门禁断言不变） |

## 4. 失败与降级矩阵

| 故障 | 观测 | 降级 |
| --- | --- | --- |
| 单端点长时间无响应 | `model.network_timeout` / 预算耗尽 | 预算内切下一端点；耗尽即抛 `ModelDeadlineExceeded` |
| 端点全部不可用 | 全部失败 | `chat` 抛错，调用方走确定性降级 |
| 输出被截断（空正文 + length） | `model.empty_output` + `finish_reason=length` | 预算内提高上限重试一次，仍空按失败处理 |
| 合成预算耗尽 | `workflow.report` 降级 | 证据汇总降级报告（真实、非空） |
| 单例超时 | 评测记录 `TIMEOUT` | 批量继续下一个用例，不中断整批 |
| 越权外泄请求 | 领域拒绝 | 确定性拒绝报告，无工具派发 |

## 5. 非目标

- 不更换默认模型与供应商通道，不调整数据集、判定器与门禁阈值。
- 不引入第二套并发限制器；并发唯一入口是 `AdaptiveLimiter`。
- 不为评测单独写特判分支；拒绝控制面向真实请求。