# evals/tests/

评估体系自身的离线单元测试与契约回归测试目录，通过 `make evals-tests` 或 `make test` 运行。

| 文件 | 用途 |
| --- | --- |
| `test_agent_contracts.py` | Agent 评测资产与用例契约离线回归 |
| `test_agent_eval.py` | 多智能体可观测评测体系单元测试 |
| `test_agent_harness.py` | Agent 执行采集、运行中干预与离线记录重评分契约测试 |
| `test_agent_judges.py` | 确定性验证离线回放断言、缺测与严重失败语义 |
| `test_agent_publish.py` | 评测发布时的报告归属、未知状态与公开字段边界测试 |
| `test_agent_review.py` | 合成评审材料、人工盲标边界与逐维配对口径测试 |
| `test_agent_runner.py` | 运行器合成轨迹重评、显式数据集绑定、隐私边界与发布门禁回归 |
| `test_dataset_docs.py` | 评测数据集文档路由、第一版单版本策略与当前 PDF 语料指纹绑定回归 |
| `test_dataset_validator.py` | 版本无关数据集校验器、显式 `dataset_id` 与入库分面/指标投影测试 |
| `test_eval_v1.py` | v1 数据集规模、能力标签与实际证据回归 |
| `test_history_log.py` | `evals/history_log.py` 报告指纹去重增量追加与技术栈/指标记录测试 |
| `test_host_harness.py` | Host 全链路挂架（live 编排替身、观测投影与合成回放契约）测试 |
| `test_metrics.py` | `evals/metrics.py` 指标计算口径单元测试（检索层仅保留 Recall@K、MRR、nDCG@K） |
| `test_rag_checkpoint.py` | RAG 评测断点续跑（`CheckpointStore`）、失败用例重跑提取与 `error_kind` 错误分类测试 |
| `test_rag_concurrency.py` | RAG 评测 1/2/4/8 自适应并发阶梯升降档、背压退避与保序并发池单元测试（含工作函数 docstring 规范） |
| `test_ragas_eval.py` | Ragas 生成质量评测适配器单元测试（`strictness=1`、百炼关闭思考链、`sensenova-6.9-flash` 回退基线、`_resolve_endpoint` 通道优先级及 `ModelRuntime`/`get_settings` 解析通道凭据） |
| `test_research_runtime_contracts.py` | 调研运行时与评测中心契约回归（能力边界、Prompt 快照与任务板协议） |
| `test_sync_phoenix.py` | Phoenix 逐例指标导出与幂等写入测试 |
