"""数据库基线：一次性建立当前完整 schema。

历史迁移已压平为单一基线，建表语句固化在同目录的 `sql/001_baseline.sql`，
与生产库 `pg_dump --schema-only` 的输出保持一致；后续结构变更一律在此基线上追加迁移。
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "001_baseline"
down_revision = None
branch_labels = None
depends_on = None

_BASELINE_SQL = Path(__file__).resolve().parents[1] / "sql" / "001_baseline.sql"

DOWNGRADE_SQL = """DO $$ DECLARE item record;
BEGIN
  FOR item IN SELECT tablename FROM pg_tables
      WHERE schemaname = 'public' AND tablename <> 'alembic_version' LOOP
    EXECUTE 'DROP TABLE IF EXISTS public.' || quote_ident(item.tablename) || ' CASCADE';
  END LOOP;
END $$;"""


def upgrade() -> None:
    """按基线 SQL 建立全部表、索引、约束与向量扩展。"""
    op.get_bind().exec_driver_sql(_BASELINE_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    """删除基线建立的全部表与序列，保留 Alembic 自己的版本表。"""
    op.get_bind().exec_driver_sql(DOWNGRADE_SQL)
