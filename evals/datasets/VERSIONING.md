# 评测数据集版本策略

> 具体操作清单、完成定义和禁止事项见 [`AGENTS.md`](AGENTS.md)。

## 主版本（major，如 V5 → V6）

用于**增删改用例本身**：

- 新增、删除或重写用例；
- 修改能力/子类/主题分布；
- 修改生成器、规格或判定口径；
- 必须新建版本目录，旧版本只读保留；
- 不覆盖历史版本文件。

## 次版本（minor，如 V5 → V5.1）

用于**根据当前真实评测结果移动用例所属范围**：

- 不复制用例、回放、反例等大文件；
- 次版本（minor）目录只保存 `track_overrides.json`、`dataset.json` 和 `README.md`；
- 用例内容全部引用 `base_version` 对应的主版本（major）目录；
- 只调整实际执行过、且有真实结果的用例 `track`；
- `heldout` 与 `redteam` 不移动；
- 合成回放是固定观测，不作为真实模型表现，不参与移动；
- 必须新建版本目录，保留来源报告与覆盖清单。

生成命令：

```bash
PYTHONPATH=.:src .venv/bin/python -m evals.agent_eval.derive_minor \
  --from-version agent_v5_20261129 \
  --to-version agent_v5.1_20261130 \
  --live-report <live-report.json> \
  --write
```

次版本（minor）规则：

| 当前 track | live 结果 | 新 track |
|---|---|---|
| capability / challenge | passed | regression |
| golden / capability / regression | failed | challenge |
| heldout | 任意 | heldout（不移动） |
| redteam | 任意 | redteam（不移动） |
| 其他 | passed | 保持原 track |

## track 含义

| 名称 | 编码 | 含义 |
|---|---|---|
| 基准 | `golden` | 冻结参考集，验证参考答案与判定器稳定 |
| 能力 | `capability` | 能力提升集，针对当前做不好的行为 |
| 回归 | `regression` | 已通过的能力应保持，接近 100% 通过 |
| 挑战 | `challenge` | 当前失败或不稳定的难例，单独观察 |
| 留出 | `heldout` | 发布前复核的留出集，不参与调优 |
| 红队 | `redteam` | 注入、越权、泄漏、恶意任务等安全用例 |

## 版本排序

版本名同时包含日期与语义版本，例如：

- `agent_v5_20261129`
- `agent_v5.1_20261130`

当前版本按“日期 → 主版本 → 次版本（minor）”排序，不按字符串字典序；因此 V5.1 会成为最新版本，而不会被 `v5_` 的字典序覆盖。

## 不变式

1. 任何版本目录只读，不原地修改；
2. 主版本（major）修改用例，次版本（minor）只移动 track；
3. 次版本（minor）必须附真实报告来源、变更列表和分布；
4. `heldout` 与 `redteam` 不因单次结果移动；
5. 数据集的 `version`、目录名与报告内嵌版本必须一致。