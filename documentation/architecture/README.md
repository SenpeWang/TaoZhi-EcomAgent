# 架构规格

- [分层规则](LAYERS.md)：domain / application / infrastructure / interface / composition root 的职责与依赖约束。
- [端口规格](PORTS.md)：domain 端口、application 契约与组合根注入规则。
- [架构度量](METRICS.md)：分层债务指标与基线（ratchet，只降不升）。
- [调研 Host](research-host.md)：Router、Mission/Worker、Thread/Run、消息收件箱、交付/独立验收与操作账本规格。
- [调研 Super Agent](research-super-agent.md)：DSH Agent Teams 形态（lead 工具循环、subagent 树、共享 Team 任务板、消息收件箱与 wait/interrupt）。
- [模型运行期韧性](model-runtime-resilience.md)
- [AI 层](ai-layer.md)：Provider/Models、事件流、认证、usage 与故障转移。
- [Agent Harness](agent-harness.md)：循环内核（契约/`Agent`）、原生工具调用会话、业务运行层（`AgentHarness`/工具账本）与缓存不变量。

本目录是分层架构与端口的 SDD 唯一规格来源；实现必须与规格一致，先测试后实现，不保留兼容别名。