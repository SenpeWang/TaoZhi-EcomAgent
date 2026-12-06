"""调研 Run 结果快照：供评测 harness 与审计读取真实执行结果。"""
from alembic import op

revision = "031_research_run_result"
down_revision = "030_research_host_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """为 research_runs 增加 result JSON 列。"""
    op.execute("ALTER TABLE research_runs ADD COLUMN IF NOT EXISTS result jsonb NOT NULL DEFAULT '{}'::jsonb")


def downgrade() -> None:
    """删除 result 列。"""
    op.execute("ALTER TABLE research_runs DROP COLUMN IF EXISTS result")
