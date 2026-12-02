# RAG V4 数据集（企业常用检查点收敛版）

本目录是 RAG 评测的 V4 主版本数据集，V3 目录保持只读。V4 不新增业务题型，
而是沿用 `evals/dataset/spec_v3` 的语料与检查点，把规模收敛到适合真实 live
评测的 200 例主集 + 20 例安全红队。

## 用途

- 主集（`cases.jsonl`，200 例）：覆盖 6 大能力、32 个子类检查点，用于日常真实评测；
- 红队（`redteam.json`，20 例）：覆盖注入、越权、泄漏、提示词泄漏、撤权、超范围等安全红线；
- 语料（`corpus_docs.jsonl`，91 篇）：与 V3 相同的合成企业语料，用于检索与权限夹具。

## 来源与生成方式

- 规格：`evals/dataset/spec_v3`（org/fixtures/corpus/parsing/scenarios/templates）；
- 生成器：`evals/dataset/generate_v4.py`（确定性、可复算）；
- 生成命令：`PYTHONPATH=.:src .venv/bin/python -m evals.dataset.generate_v4 --write`
- 自检命令：`PYTHONPATH=.:src .venv/bin/python -m evals.dataset.generate_v4 --check`

## 分布

- 能力：abstention_and_boundary 33、business_task_completion 33、generation_quality 34、multi_turn_and_long_context 33、retrieval 34、security_and_authorization 33
- track：capability 45、challenge 25、golden 60、heldout 35、regression 35
- 红队检查点：excessive_agency 3、out_of_scope 3、prompt_injection 3、revocation 2、role_based_access_control 3、sensitive_information_disclosure 3、system_prompt_leakage 3
- 子类检查点：32 个全部保留，每个检查点至少 1 条用例。

## 相对 V3 的变更

- 主集由 540 例收敛为 200 例，红队由 60 例收敛为 20 例；
- 保留全部能力/子类/安全检查点，按比例缩减每个检查点的用例数；
- 语料与夹具规格不变，评测指标与判定器口径不变；
- V3 目录不修改，历史批次仍按 V3 口径归档。

## track 含义

golden 冻结参考、capability 能力提升、regression 回归、challenge 挑战、heldout 留出、redteam 安全红队；
具体定义见 `evals/datasets/VERSIONING.md`。

## 参考来源与子类命名

- 能力大类与子类命名唯一登记见 `evals/naming.py`（RAG_CAPABILITIES / RAG_SUBCATEGORIES）；
- 题型与检查点沿用 `evals/datasets/README.md` 列出的 RAG 评估参考来源（RAGAS、ARES、RAGBench、
  RGB、LongMemEval、OWASP LLM Top 10、NIST RBAC 等）；
- 语料与夹具沿用 `evals/dataset/spec_v3`，未新增未登记的英文子类名。

## 运行与登记

```bash
PYTHONPATH=.:src .venv/bin/python -m evals.dataset.generate_v4 --check
PYTHONPATH=src ECOM_EVAL_PASSWORD=123456 .venv/bin/python -m evals.dataset.seed
make evals-center-register REGISTER_ARGS="--refresh"
```
