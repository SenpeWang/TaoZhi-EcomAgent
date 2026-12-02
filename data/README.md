# 数据目录说明

本目录记录合并后的企业知识文档、演示和评测夹具，以及本机运行数据。[项目结构](../STRUCTURE.md)

| 目录 | 内容 |
| --- | --- |
| `consolidated/` | 按业务域合并后的企业长文档原件（PDF/Word）与来源清单 |
| `incoming/<tenant_id>/` | 待解析的企业原件（PDF/Word） |
| `private/<mode>/` | 文件存储适配器保存的授权入库原件 |
| `runtime/`、`reports/<tenant_id>/` | 本机运行记录与业务报告 |
| `index/`、`embeddings/`、`graph/` | 演示初始化资料和各环境的派生索引 |

## 合并知识文档

`consolidated/` 保存按业务域合并后的长文档：制度、SOP、售后、质检、通知、手册、兼容、SKU、培训、产品规格与标准资料各一份。每份文档的来源标题、原作编号、版本、文件摘要登记在 [合并清单](consolidated/manifest.json)；需要追溯原始来源时按清单读取 `sources` 字段（原始单篇文件已按计划删除）。

合并产物是知识库唯一展示的业务资料。新增或调整合并文档后运行 `scripts/import_corpus.py --purge` 重建切片与向量。

企业附件、运行记录和派生索引由对应环境保管。上传权限、生效流程与问答验收见资料手册。[资料与问答手册](../documentation/knowledge-base/)

## 版本库范围

| 目录 | 是否入库 | 说明 |
| --- | --- | --- |
| `consolidated/`、`archive/`、`incoming/` | 是 | 合并后的企业资料与原件 |
| `golden_questions.jsonl`、`eval/`、`index/`、`embeddings/` | 是 | 问答与评测资产 |
| `runtime/` | 否 | 会话快照、记忆与产物，随运行变化 |
| `private/test/` | 否 | 测试环境上传夹具 |

需要留存运行产物时，由使用者在本机另行归档，不进入仓库。