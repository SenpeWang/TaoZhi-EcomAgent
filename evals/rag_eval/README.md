# evals/rag_eval/

企业知识库 RAG 三层评测运行器（检索层、对抗红队层、行为生成层），维护约定见 [`AGENTS.md`](./AGENTS.md)。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 包初始化模块 |
| `adversarial.py` | 对抗层红队金丝雀集校验、规则判定与 1/2/4/8 自适应并发执行（`phase_adversarial`） |
| `behavior.py` | 行为层端到端问答、确定性规则校验与 Ragas 生成质量评估（`phase_behavior`，支持自适应并发） |
| `checkpoint.py` | 按 `(phase, case_id, round)` 持久化逐例断点，支持 `--resume` 与 `--retry-failed-from` |
| `client.py` | 运行期配置 `EvalConfig`、API/鉴权会话客户端、遥测采集与实时进度输出 |
| `concurrency.py` | 2 的幂阶梯（1/2/4/8）自适应并发度控制器与滑动窗口并发池（`AdaptiveConcurrencyController`、`run_adaptive_pool`） |
| `ragas_eval.py` | 基于 Ragas 框架的 `faithfulness`、`answer_relevance`（`strictness=1`）、`context_precision`、`context_recall` 评估适配器（统一经 `_resolve_endpoint` 与 `ModelRuntime.resolve_endpoint` 解析端点） |
| `reporting.py` | 六项核心指标聚合（`six_metrics`）、看板输出、配对 Bootstrap 对比与门禁判定（`gate_check`） |
| `retrieval.py` | 检索层评测执行（HyDE/混合检索）与 Recall/MRR/nDCG 汇总（`phase_retrieval`） |
| `run.py` | 命令行入口 `python -m evals.rag_eval.run`，支持 `--concurrency auto\|N` 编排三层评测、台账追加与基线保存 |
| `scenarios.py` | 多轮会话隔离与权限访问前置轮次场景构造辅助 |
| `AGENTS.md` | RAG 评测红线、指标口径与记录路由约定 |
| `测评记录.md` | 真实 `live` 运行公开摘要台账 |
