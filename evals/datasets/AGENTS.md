# evals/datasets/ — 数据集创建与冻结规则

> 新增、修改或升级数据集前，须先读本文件、[VERSIONING.md](VERSIONING.md)、[README.md](README.md)、`evals/naming.py` 与对应体系 `AGENTS.md`。

## 1. 当前版本与唯一版本规则

- 当前版本：RAG `rag_v1_20261203`（180 主集 + 20 红队），Agent `agent_v1_20261203`（52 文档调研 + 28 合成行为回放 + 20 安全用例）。
- 只保留第一版；不创建 v2/v3，不用新目录、别名或双写字段承载修订。
- 测试集必须基于当前 `data/documents` 的 50 份 PDF 生成，并在 `dataset.json` 绑定 `source_corpus_sha256`；PDF 变化时修订并入第一版并重算 sha256。
- 仅在 Senpe 明确要求时才允许创建新版本。

## 2. 完成定义

- `make evals-agent-replay`（`scripts/validate_eval_datasets.py --check`）与 `evals/tests/test_dataset_docs.py` 通过。
- `evals/datasets/README.md`、两套体系 `AGENTS.md` 与 `STRUCTURE.md` 已同步。
- 入库后用例受 `eval_dataset_cases.status`（`draft` / `frozen` / `archived`）生命周期约束；未获人工明确要求不设置 active 基线。

## 3. 禁止事项

- 禁止用旧 PDF 生成的数据集跑分，禁止覆盖历史报告分数。
- 禁止为通过门禁修改数据、判定器或阈值。
- 禁止新增未在 `evals/naming.py` 登记的英文子类名。
