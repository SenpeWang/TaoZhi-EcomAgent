"""删除已无写入者的子任务依赖表：Team 任务板不再表达 DAG 依赖。"""
from alembic import op

revision = "033_drop_subtask_deps"
down_revision = "032_drop_subtask_comments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """删除子任务依赖表。"""
    op.execute("DROP TABLE IF EXISTS research_subtask_deps")


def downgrade() -> None:
    """按旧结构重建依赖表。"""
    op.execute("""
        CREATE TABLE research_subtask_deps (
            task_id text NOT NULL REFERENCES research_subtasks(id) ON DELETE CASCADE,
            depends_on_id text NOT NULL REFERENCES research_subtasks(id) ON DELETE CASCADE,
            PRIMARY KEY (task_id, depends_on_id),
            CHECK (task_id <> depends_on_id)
        )
    """)