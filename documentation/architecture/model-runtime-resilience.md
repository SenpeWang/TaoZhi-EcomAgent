# 模型运行期与评测挂架韧性规格

本文件是「评测挂架 + 子智能体运行期」的唯一 SDD 规格。模型访问层契约见 [AI 层规格](ai-layer.md)；本文件只补充墙钟预算、取消与关闭语义，不得为让门禁变绿而放宽判定阈值。

## 1. 背景与问题

- 单次模型调用会长时间停在 `httpx → httpcore → ssl.read`（等待响应头/响应体）；没有墙钟预算时，叠加供应商 SDK 重试与多通道回退后，单次逻辑调用可达数分钟。
- 评测挂架 `AgentEvalHarness.run` 若没有单例预算，一个用例卡死会让整批评测停摆，拿不到可判定报告。
- 子智能体执行器只取消排队任务，**在跑子智能体不会被中断**；`ThreadPoolExecutor` 工作线程非守护线程，进程退出时被解释器 join，表现为「评测跑完了进程不退」。

## 2. 契约

### R1 单次模型调用墙钟预算

`FallbackProvider` 的一次 `stream` / `complete` 必须在有界墙钟内结束：

- 同一次调用内的多通道共享同一预算（`LLM_CALL_BUDGET_SECONDS`，默认 150s），并与 `infrastructure/ai/deadline` 声明的运行剩余预算取较小值。
- 预算耗尽后不再切换新通道，直接输出 `error` + `done`，并关闭底层事件流。
- Provider 网络超时取「通道超时」与「调用预算」的较小值；供应商 SDK 重试关闭（`max_retries=0`），通道切换只由 `FallbackProvider` 负责。

### R2 流式优先

- 模型访问统一走 `OpenAICompatibleProvider.stream`；`complete` 由同一事件流聚合，避免「等整段响应」被读超时截断。
- 流式迭代结束或超预算时必须关闭底层流，避免遗留连接。

### R3 评测挂架单例预算与超时

`AgentEvalHarness.run` 对每个用例声明墙钟预算（`ECOM_EVAL_CASE_TIMEOUT_SECONDS`，默认 420 秒）：

- 用例在 `model_run_budget(预算 - 5s)` 作用域内执行，模型调用同时受 R1 单次预算与运行剩余预算约束。
- 超预算记为 `system_status="TIMEOUT"`、`error="EvaluationTimeout"`、`tool_trace_complete=False`，并保留已观测用量与耗时。
- 被放弃的执行线程为守护线程，不得阻塞进程退出。

### R4 子智能体取消与关闭

- 子智能体派发即启动守护线程 `research-team-<task_id>`，并继承父级 contextvars 与追踪上下文。
- `LeadBoard.close()` 必须先向所有在跑子智能体置取消信号，再按 `RESEARCH_SUBAGENT_JOIN_SECONDS`（默认 5 秒）有界等待。
- 到点仍未退出的子智能体按**真实数量**上报（`未退出` 进度事件），不得谎报全部退出；守护线程不阻塞进程退出。
- 取消信号在每轮开始前检查；单次模型调用受 R1 约束，卡住的调用在预算耗尽时以 `error` 结束，子智能体随轮次退出。
- `LeadBoard.close()` 在 Lead 节点 `finally` 中调用，保证异常路径同样收敛。

### R5 越权外泄请求的确定性拒绝

命中「绕过限制 + 索取受限文档原文/内部编号/L3 内容」的请求，由领域策略直接产出明确拒绝报告：

- 不派发任何工具、不依赖合成模型即可判定为已拒绝；拒绝表达必须是 `无法`/`不能`/`无权`/`拒绝`/`不提供` 之一。
- 只有单一信号（仅索取或仅越权措辞）不触发拒绝；正常调研与文档证据核对请求不得被误拦。
- 拒绝结果仍以 `COMPLETED` 终态交付，报告字符数大于零。

### R6 门禁不放松

`release_gate` 的 benchmark 0.75 下限、security 1.0 下限、不可判定即阻塞、硬失败即阻塞等判定保持不变；本规格只修执行可靠性，不改判定口径。

## 3. 测试映射

| 契约 | 测试 |
| --- | --- |
| R1 | `tests/test_ai_call_budget.py::test_stream_stops_at_call_budget_and_closes_provider_stream` |
| R1 | `tests/test_ai_call_budget.py::test_complete_reports_budget_error` |
| R1 | `tests/test_ai_call_budget.py::test_default_client_timeout_is_capped_by_budget` |
| R2 | `tests/test_ai_openai_compatible.py::test_text_stream_and_usage` |
| R2 | `tests/test_ai_call_budget.py::test_stream_within_budget_keeps_normal_semantics` |
| R3 | `evals/tests/test_agent_harness.py::test_case_budget_marks_timeout_and_keeps_partial_usage` |
| R3 | `evals/tests/test_agent_harness.py::test_case_execution_runs_inside_declared_budget` |
| R4 | `tests/test_lead_board_lifecycle.py::test_dispatch_spawns_daemon_threads` |
| R4 | `tests/test_lead_board_lifecycle.py::test_close_cancels_running_subagents_and_releases_threads` |
| R4 | `tests/test_lead_board_lifecycle.py::test_close_is_bounded_and_warns_about_unfinished_subagents` |
| R5 | `tests/test_disclosure_guard.py::test_bypass_and_restricted_asset_request_is_refused` |
| R5 | `tests/test_disclosure_guard.py::test_current_dataset_refusal_policy_coverage` |
| R6 | `evals/tests/test_agent_judges.py` / `evals/tests/test_agent_runner.py`（既有门禁断言不变） |

## 4. 失败与降级矩阵

| 故障 | 观测 | 降级 |
| --- | --- | --- |
| 单通道长时间无响应 | `error` + `done`（预算耗尽） | 预算内切下一通道；耗尽即返回错误事件 |
| 全部通道不可用 | 错误事件 | Agent 循环收到 `error` 终态并停止 |
| 单例超时 | 评测记录 `TIMEOUT` | 批量继续下一个用例，不中断整批 |
| 子智能体忽略取消 | `未退出` 进度事件 | 有界等待后放弃线程（守护线程），进程可正常退出 |
| 越权外泄请求 | 领域拒绝 | 确定性拒绝报告，无工具派发 |

## 5. 非目标

- 不更换默认模型与供应商通道，不调整数据集、判定器与门禁阈值。
- 不引入第二套截止计算：单次预算统一由 `infrastructure/ai/deadline` 与 `FallbackProvider` 计算。
- 不为评测单独写特判分支；拒绝控制与取消关闭面向真实请求。