# evals/datasets/ — 数据集创建与冻结规则

> 任何模型在新增、修改或升级数据集前，必须先读根 `AGENTS.md`、本文件、`VERSIONING.md`、`README.md`、`evals/naming.py` 与对应体系 `AGENTS.md`。

## 1. 当前版本

- RAG：`rag_v1_20261203`（180 主集 + 20 红队）
- Agent `agent_v1_20261203` 有 52 道文档调研、28 道合成行为回放与 20 道独立安全用例。

测试集必须基于当前 `data/documents` 的 50 份 PDF 生成。哪个版本匹配当前 PDF 清单，哪个就是 v1。

## 2. 唯一版本规则

1. 只保留第一版；不创建 v2/v3，不用新目录承载修订；
2. 修订直接并入第一版，重算 `dataset.json` 与文件 sha256；
3. `dataset.json` 顶层必须写 `source_corpus_sha256`，等于当前 PDF 清单稳定指纹；
4. 新版本只有在 Senpe 明确要求时才允许创建；
5. 禁止用别名、复制目录或双写字段维持两套版本。

## 3. 第一版文件清单

RAG：

```text
rag_v1_20261203/
├── dataset.json
├── README.md
├── cases.jsonl
└── redteam.json
```

Agent：

```text
agent_v1_20261203/
├── dataset.json
├── README.md
├── research_cases.json
├── research_live_cases.json
├── research_replay.json
└── research_counterexamples.json
```

`dataset.json` 必须登记：

- `version` 等于目录名；
- `source_corpus_sha256` 等于当前 PDF 指纹；
- `suites` 的 `dataset_id`（格式 `<suite>-<version>`）、`eval_kind/name/description/case_count/content_sha256/files/modes/scopes` 与 `validation` 契约（RAG 主集的 `answerability_distribution`、`require_all_question_types`、`min_answerable_fact_chars`、`min_visual_docs`；红队的 `category_count`；Agent 的 `suite_distribution`、`replay_case_count`、`require_live_cases_file`、`require_replay_coverage`）；
- `files` 的 sha256 与实际文件一致。

## 4. 实验记录

- 数据集目录只保存数据、描述符、README 和冻结规则；
- 详细逐例实验结果、失败日志与 Trace 只写 `../../docs/private/评测实验记录.md`（已忽略，禁止上传 GitHub）；
- 受版本控制的文件只保留摘要、来源、版本和可复现命令。

## 5. 完成定义

- `PYTHONPATH=.:src .venv/bin/python -m scripts.validate_eval_datasets --check`（即 `make evals-agent-replay`）通过；
- `evals.runtime_snapshot.verify_corpus(version)` 与 `verify_suite_files(version, suite)` 通过；
- `evals/tests/test_dataset_docs.py` 通过；
- `datasets/README.md`、两套体系 `AGENTS.md`、`STRUCTURE.md` 已同步；
- 入库登记后用例写入 `eval_dataset_cases` 并受 `status`（`draft` / `frozen` / `archived`）生命周期约束；
- 报告中内嵌的数据集版本与 sha256 可校验；
- 不设置评测中心 active 基线，除非人工明确要求。

## 6. 禁止事项

- 禁止用旧 PDF 生成的数据集跑分；
- 禁止无 `dataset.json`、无 `README.md`、无来源的数据集；
- 禁止覆盖历史报告中的分数；
- 禁止为通过门禁修改数据、判定器或阈值；
- 禁止新增未在 `evals/naming.py` 登记的英文子类名。
