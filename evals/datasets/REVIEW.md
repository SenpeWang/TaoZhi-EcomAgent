# 当前评测数据集核对清单

更新时间：2026-12-03

- RAG 当前版本：`rag_v2_20261204`（180 主集 + 20 红队，身份映射修正）
- Agent 当前版本：`agent_v1_20261203`（180 主集 + 20 红队）
- 旧版本、旧基线、旧报告与旧评测记录均已删除，只保留当前版本。

## 1. 规模

| 体系 | 版本 | 主集 | 红队 | 合计 | 依赖 |
| --- | --- | ---: | ---: | ---: | --- |
| RAG | `rag_v2_20261204` | 180 | 20 | 200 | v1 修正评测身份映射 |
| RAG | `rag_v1_20261203` | 180 | 20 | 200 | 历史版本 |
| Agent | `agent_v1_20261203` | 180 | 20 | 200 | 当前 50 份企业 PDF 文档 |

## 2. track 分布

| 体系 | 基准 | 能力 | 回归 | 挑战 | 留出 | 红队 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| RAG | 54 | 40 | 32 | 26 | 28 | 20 |
| Agent | 54 | 40 | 32 | 26 | 28 | 20 |

## 3. 核对项

- `dataset.json.version` 与目录名一致；
- `files` sha256 与实际文件一致；
- RAG 覆盖 6 大能力、32 子类、7 类红队检查点；
- Agent 覆盖 6 大能力、31 子类、6 个 track；
- 用例引用当前 `DOC_*` 文档 ID，不引用已删除的历史夹具；
- 评测中心已登记当前版本，旧注册已删除；
- 首次真实评测前不设置 active 基线。

## 4. 核对命令

```bash
make evals-tests
make evals-center-register
make evals-center-check
PYTHONPATH=.:src .venv/bin/python scripts/build_eval_v1.py
PYTHONPATH=.:src .venv/bin/python scripts/build_document_dataset.py
```