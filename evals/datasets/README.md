# 评测数据集版本矩阵

仓库只保留**第一版**数据集。测试集必须基于当前 `data/documents` 的 50 份 PDF 生成；哪个版本匹配当前 PDF 清单，哪个就是 v1。

| 体系 | 版本 | 主集 | 红队 | 合计 | 绑定 |
| --- | --- | ---: | ---: | ---: | --- |
| RAG | `rag_v1_20261203` | 180 | 20 | 200 | 当前 PDF 指纹 |
| Agent | `agent_v1_20261203` | 80 | 20 | 100 | 当前 PDF 指纹 |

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
- RAG 覆盖 6 大能力、32 子类；Agent 覆盖 6 大能力、31 子类；
- 用例只引用当前 `data/documents` 的 `DOC_*` 文档；
- 版本矩阵与两套体系 `AGENTS.md` 的“当前版本”同步；
- 首次真实评测前不设置评测中心 active 基线。

## 维护规则

- PDF 变化时按新原件重编第一版用例。运行 `PYTHONPATH=.:src .venv/bin/python -m scripts.rebuild_eval_v1` 校验已编写的题目和证据，再刷新描述符。
- 旧报告与旧基线已删除；只保留基于当前 v1 的新结果；
- 任何用例内容变化都必须重算 `dataset.json` 的 sha256 与 `source_corpus_sha256`；
- 评测中心登记、报告发布与基线设置由人工执行。
