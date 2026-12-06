"""删除已退役的子任务评论表：Host 交付/消息机制取代该通道。"""
from alembic import op

revision = "032_drop_subtask_comments"
down_revision = "031_research_run_result"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """删除评论表与索引。"""
    op.execute("DROP INDEX IF EXISTS idx_research_subtask_comments_task")
    op.execute("DROP TABLE IF EXISTS research_subtask_comments")


def downgrade() -> None:
    """按旧结构重建评论表。"""
    op.execute("""
        CREATE TABLE research_subtask_comments (
            id bigserial PRIMARY KEY,
            task_id text NOT NULL REFERENCES research_subtasks(id) ON DELETE CASCADE,
            author_agent text NOT NULL,
            body text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
