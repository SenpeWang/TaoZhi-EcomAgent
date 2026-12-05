# 数据目录说明

本目录保存当前 50 份正式企业 PDF 文档与企业运行数据。[项目结构](../STRUCTURE.md)

| 目录 | 内容 |
| --- | --- |
| `documents/` | 50 份企业 PDF 文档、稳定文档 ID、页数与 sha256 清单，以及正文文本 |
| `incoming/<tenant_id>/` | 待解析的企业原件（PDF/Word） |
| `private/<mode>/` | 文件存储适配器保存的授权入库原件 |
| `runtime/`、`reports/<tenant_id>/` | 本机运行记录与业务报告 |
| `index/`、`embeddings/`、`graph/` | 各环境的派生索引 |

## 文档清单

`documents/manifest.json` 登记每份文档的 `DOC_*` 稳定编号、标题、类别、密级、页数、PDF 路径、正文文本路径与 sha256。知识库、RAG 评测与 Agent 评测均以该清单为准；旧版合并文档与旧评测数据已删除。

导入：

```bash
PYTHONPATH=.:src .venv/bin/python scripts/import_corpus.py --purge
```

企业附件、运行记录和派生索引由对应环境保管。[资料与问答手册](../documentation/knowledge-base/)

## 版本库范围

| 目录 | 是否入库 | 说明 |
| --- | --- | --- |
| `documents/` | 是 | 50 份企业 PDF、正文与清单 |
| `incoming/` | 是 | 待解析的企业原件 |
| `golden_questions.jsonl`、`index/`、`embeddings/`、`graph/`、`reports/` | 是 | 问答与评测资产、派生索引与报告 |
| `archive/` | 否 | 旧业务数据库迁移来源，由对应环境保管 |
| `runtime/` | 否 | 会话快照、记忆与产物，随运行变化 |
| `private/test/` | 否 | 测试环境上传夹具 |
