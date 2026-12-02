# evals/datasets/ — 数据集创建、版本升级与文档维护规则

> 本文件是评测数据集工作的唯一入口。任何模型在新增、修改或升级数据集前，必须先读：
>
> 1. [`../../AGENTS.md`](../../AGENTS.md)
> 2. 本文件
> 3. [`VERSIONING.md`](VERSIONING.md)
> 4. [`README.md`](README.md)
> 5. [`../naming.py`](../naming.py)
> 6. 对应体系的 [`../agent_eval/AGENTS.md`](../agent_eval/AGENTS.md) 或 [`../rag_eval/AGENTS.md`](../rag_eval/AGENTS.md)

## 1. 两个维度：主版本（major） vs 次版本（minor）

| 版本 | 改什么 | 目录内容 | 是否复制用例 |
|---|---|---|---|
| **主版本（major）** `v5 → v6` | 增删改用例、规格、生成器、判定口径 | 完整数据集目录 | 是，新版本独立持有内容 |
| **次版本（minor）** `v5 → v5.1` | 只按真实 live 结果移动 `track` | `track_overrides.json` + `dataset.json` + `README.md` | **否，引用 base_version** |

硬性规则：

- 次版本（minor）**禁止**复制 `research_cases.json`、`research_replay.json`、反例、Web 回放等大文件；
- 次版本（minor）只保存 `track_overrides.json`，用例内容全部来自 `base_version` 指向的主版本（major）；
- 主版本（major）才允许增删改用例本体；
- `heldout` 与 `redteam` 不因单次结果移动；
- 合成回放是固定观测，不作为真实模型表现，不参与次版本（minor）移动；
- 任何版本目录只读，不原地覆盖历史。

当前版本：

- RAG：`rag_v4_20261202`（200 主集 + 20 红队；历史 `rag_v3_20261124` 只读）
- Agent：`agent_v5.1_20261130`，`base_version = agent_v5_20261129`

## 2. 主版本（major）创建清单

1. 在生成器/规格中创建新用例集，不修改历史版本；
2. 新建 `evals/datasets/<system>_vN_YYYYMMDD/`；
3. 写入 `research_cases.json`、`research_replay.json`、`research_counterexamples.json`、`web_replay.json`（Agent）
   或 `cases.jsonl`、`corpus_docs.jsonl`、`redteam.json`、`manifest.json`（RAG）；
4. 写入 `dataset.json`：
   - `version` 必须等于目录名；
   - `suites` 写明 `eval_kind/name/description/case_count/content_sha256/files/modes/scopes`；
   - `files` 的 sha256 与实际文件一致；
   - 次版本（minor）另加 `base_version`，且 `files` 只登记 `track_overrides.json`；
5. 写入 `README.md`，至少包含：
   - 数据集用途和适用范围；
   - 来源/生成方式（合成、生成器/seed、报告来源）；
   - 每个 track 的含义和本次分布；
   - 本次新增/删除/修改的用例范围；
   - 参考来源与子类命名登记；
6. 补测试并跑门禁（见第 5 节）；
7. 更新 [`README.md`](README.md) 版本矩阵、[`../../STRUCTURE.md`](../../STRUCTURE.md)（新目录），
   以及对应体系的 [`../agent_eval/AGENTS.md`](../agent_eval/AGENTS.md) 或
   [`../rag_eval/AGENTS.md`](../rag_eval/AGENTS.md) 中的“当前版本”；
8. 登记评测中心并确认前端显示当前版本。

## 3. 次版本（minor）创建清单

1. 用当前 Agent 数据集执行一次真实 live 评测，保存报告；
2. 运行派生工具（只接受 live 报告）：

```bash
PYTHONPATH=.:src .venv/bin/python -m evals.agent_eval.derive_minor \
  --from-version agent_v5_20261129 \
  --to-version agent_v5.1_20261130 \
  --live-report <live-report.json> \
  --write
```

3. 派生结果只能包含：

```text
agent_v5.1_YYYYMMDD/
├── dataset.json          # base_version 指向主版本（major）
├── track_overrides.json  # case_id -> new track
└── README.md             # 来源、结果、分布、变更、参考来源
```

4. 校验：

```bash
PYTHONPATH=.:src .venv/bin/python -c "from evals import runtime_snapshot; print(runtime_snapshot.current_dataset_version('agent'))"
PYTHONPATH=.:src .venv/bin/python -m evals.dataset.schema  # 如涉及 RAG
make evals-tests
make evals-center-register REGISTER_ARGS="--refresh"
make evals-center-check
```

5. 更新 [`README.md`](README.md) 版本矩阵、[`../../STRUCTURE.md`](../../STRUCTURE.md)（如新增目录），
   以及对应体系 AGENTS 中的“当前版本”；
6. 确认前端版本排序把 `v5.1` 排在 `v5` 之后，发起评测只显示当前版本。

次版本（minor） track 规则：

| 原 track | live 结果 | 新 track |
|---|---|---|
| capability / challenge | passed | regression |
| golden / capability / regression | failed | challenge |
| heldout | 任意 | 不移动 |
| redteam | 任意 | 不移动 |

## 4. 必须写的文档内容

每个版本 README 必须能让读者回答：

1. 这个数据集测什么、不测什么；
2. 用例怎么生成/来自哪里，是否合成；
3. 六个 track 各有多少、分别代表什么；
4. 本次版本相对上一版改了什么；
5. 参考了哪些外部方法/术语，子类英文名登记在哪里；
6. 如何运行、如何核对、如何登记。

禁止只写“已更新/已优化”这类空泛说明。

## 5. 完成定义（DoD）

- `dataset.json` 版本、目录名、报告内嵌版本一致；
- `files` sha256 校验通过；次版本（minor）递归校验 base 主版本（major）文件；
- README 的来源、分布、变更、参考链接齐全；
- `make evals-tests`、相关回放/中心自检通过；
- 评测中心已登记当前版本；
- `README.md` 矩阵和 `STRUCTURE.md` 已同步；
- 提交、推送、CI 全绿后才能结束。

## 6. 禁止事项

- 禁止把主版本（major）用例复制进次版本（minor）目录；
- 禁止无 README、无描述符、无来源的数据集；
- 禁止在已有版本上原地覆盖文件；
- 禁止为通过门禁修改数据、判定器、阈值或伪造结果；
- 禁止新增未在 `naming.py` 登记的英文子类名；
- 禁止用自定义别名维持两套字段/版本语义。