# migrations/sql/

数据库基线 DDL SQL 存放目录，由 Alembic 基线迁移脚本加载执行。

| 文件 | 用途 |
| --- | --- |
| `001_baseline.sql` | PostgreSQL 全量基线建表 SQL（包含 `vector` 扩展、业务表、评测表、索引与约束），由 `../versions/001_baseline.py` 执行 |
