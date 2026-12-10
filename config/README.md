# config/

本地与远端 CI 共用的共享测试环境定义目录，不含任何密钥或数据库口令。

| 文件 | 用途 |
| --- | --- |
| `test.env` | 定义测试模式环境变量（`ECOM_MODE=test`、`ECOM_TENANT_CODE=mofa`、`ECOM_TEST_DATABASE_URL=postgresql://ecom_test@127.0.0.1:15432/ecom_test`），数据库口令由宿主环境 `PGPASSWORD` 注入 |
