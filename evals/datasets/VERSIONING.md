# 评测数据集版本策略

## 当前策略：只保留第一版

- 当前仓库只保留 `rag_v1_20261203` 与 `agent_v1_20261203`；
- 测试集必须基于当前 `data/documents` 的 50 份 PDF 生成；
- `dataset.json.source_corpus_sha256` 绑定当前 PDF 清单指纹，`runtime_snapshot.current_dataset_version()` 只选择匹配当前 PDF 的版本；
- 不创建 v2/v3，不用第二版目录承载“身份映射修正”之类的修订；修订直接并入第一版并重算 sha256；
- 只有 Senpe 明确要求时才允许创建新版本；agent 不得自动 bump 版本。

## PDF 变化时

1. 重新生成第一版用例；
2. 同步更新 `data/documents/manifest.json`、`dataset.json.source_corpus_sha256`、`dataset.json` 文件 sha256；
3. 更新 `datasets/README.md` 与两套体系 `AGENTS.md` 的当前版本；
4. 历史报告按原语料指纹追溯。当前批次使用新语料及相匹配的描述符。
5. 在获授权的评测环境导入当前 PDF 后重新执行评测，记录新批次的实际结果。

## 不变式

1. 版本名与目录名一致；
2. `source_corpus_sha256` 必须等于当前 PDF 指纹；
3. 报告内嵌的 `dataset.version` 与 `content_sha256` 必须与数据集描述符一致；
4. 历史报告可追溯，但不得冒充当前数据集的成绩；
5. 禁止为通过门禁修改数据、判定器或阈值。

## 相关文件

- 数据集创建/冻结清单见 [`AGENTS.md`](AGENTS.md)；
- 当前矩阵见 [`README.md`](README.md)；
- 指标与门禁见 [`../BENCHMARK.md`](../BENCHMARK.md)。
