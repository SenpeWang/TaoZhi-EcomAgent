# 评测数据集版本矩阵

仓库只保留**第一版**数据集。测试集必须基于当前 `data/documents` 的 50 份 PDF 生成；哪个版本匹配当前 PDF 清单，哪个就是 v1。

| 体系 | 版本 | 主集 | 红队 | 合计 | 绑定 |
| --- | --- | ---: | ---: | ---: | --- |
| RAG | `rag_v1_20261203` | 180 | 20 | 200 | 当前 PDF 指纹 |
| Agent | `agent_v1_20261203` | 52 调研 + 28 合成 | 20 | 100 | 当前 PDF 指纹 |

## 目录

```text
evals/datasets/
├── AGENTS.md                数据集创建/冻结规则
├── VERSIONING.md            版本策略
├── README.md                本矩阵
├── rag_v1_20261203/         唯一 RAG 版本
└── agent_v1_20261203/       唯一 Agent 版本
```

## 核对清单

- `dataset.json.version` 与目录名一致；
- `dataset.json.source_corpus_sha256` 等于 `evals.runtime_snapshot.corpus_sha256()`；
- `files` sha256 与实际文件一致；
- 题型、回放场景与实际判定见各数据集 README；
- 用例只引用当前 `data/documents` 的 `DOC_*` 文档；
- 版本矩阵与两套体系 `AGENTS.md` 的“当前版本”同步；
- 首次真实评测前不设置评测中心 active 基线。

## 维护规则

- PDF 变化时按新原件重编第一版用例。运行 `PYTHONPATH=.:src .venv/bin/python -m scripts.validate_eval_datasets` 校验 `dataset.json` 中的显式 `dataset_id`、`validation` 契约、题型证据与语料指纹，再刷新描述符（只读检查加 `--check`，单版本校验加 `--version`）。
- 仓库只保留基于第一版语料与 v1 数据集的评测配置与新批次结果；
- 任何用例内容变化都必须重算 `dataset.json` 的 sha256 与 `source_corpus_sha256`；
- 评测中心将规范化用例存入 `eval_dataset_cases`，数据集生命周期通过 `eval_datasets.status`（`draft` / `frozen` / `archived`）管理，版本差异通过 `/api/evaluations/datasets/diff` 比对；登记、报告发布与基线设置由人工执行。
