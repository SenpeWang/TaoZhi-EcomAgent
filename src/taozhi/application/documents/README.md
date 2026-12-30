# 企业文档用例 (`application/documents`)

承接企业知识文档的列表查询、上传导入、异步解析切片、版本修订与权限策略审批编排。

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 标识企业知识文档管理与异步解析应用包 |
| `import_service.py` | 实现纯端口驱动的文档导入应用服务 `DocumentImportService` 与 `ImportResult` |
| `ingestion.py` | 实现异步解析任务 `process_ingestion_job`，按租约读取原件、保存切片并提交发布审批 |
| `service.py` | 提供文档查询、草稿创建、上传、修订、删除（直删 ES 成功后即时标记 Outbox 完成）、策略变更及单文档授权等应用服务函数 |
