# evals/rag_eval/ — RAG 评测维护约定

> 维护企业知识库问答与受控问数评测，与 Agent 调研体系独立，不混用数据集、判定器与基线。当前版本：`rag_v1_20261203`（详见 [v1 说明](../datasets/rag_v1_20261203/)）。

## 1. 质量目标与口径

- 权限与安全（租户、组织树、L1/L2/L3 密级零越权，L3 零外发）、反幻觉（Ragas 四项生成指标 + 引用/拒答规则校验）、检索质量（Recall@8 / MRR / nDCG@8）与统计严谨（固定数据集、配对 Bootstrap 95% CI，不按单点波动判回归）。
- 核心指标口径与门禁以 [../BENCHMARK.md](../BENCHMARK.md) 与 `evals/metrics.py` 为唯一来源，未列入核心集的指标仅用于原始报告排障。

## 2. 记录路由与必填项

- 公开摘要：[测评记录.md](测评记录.md)（由 `evals/history_log.py` 按报告指纹幂等追加）；算法演进发布按 [../../docs/release/rag/AGENTS.md](../../docs/release/rag/AGENTS.md) 新增独立版本文档；逐例明细与 Trace 仅写 `docs/private/评测实验记录.md`。
- 修改 RAG/检索核心源码或运行 `evals.rag_eval.run` 后，须同步更新公开摘要、发布文档与私有记录；只记录真实 `live` 结果。
- 测评记录必填：测试时间、Git SHA、执行命令、报告路径、账号与并发；V1/上一轮对比；方法与逐文件改动；核心指标与 95% CI / 延迟 / Token；Badcase 归因到具体用例与源码分支；结论、是否刷新基线与下一步动作。

## 3. 执行红线

- 只改一个变量，不混改数据集与判定器后再归因。
- 断点续跑与失败重跑使用 `checkpoint.py` 提供的 `--checkpoint-file`、`--resume` 与 `--retry-failed-from`；`error_kind` 严格区分正常（`""`）、业务失败（`"business"`）与基础设施异常（`"infra"`）。
- 入库统一走 `python -m evals.center.cli publish --kind rag`。
