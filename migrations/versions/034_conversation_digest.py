"""新增会话摘要表：保存跨任务复用的已核验结论，不作为回答证据。"""
from alembic import op

revision = "034_conversation_digest"
down_revision = "033_drop_subtask_deps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """创建会话摘要表。"""
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversation_digests (
            tenant_id text NOT NULL,
            owner_id text NOT NULL,
            conversation_id text NOT NULL,
            digest jsonb NOT NULL DEFAULT '{}'::jsonb,
            covered_job_ids text[] NOT NULL DEFAULT '{}',
            digest_version integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, owner_id, conversation_id)
        )
    """)


def downgrade() -> None:
    """删除会话摘要表。"""
    op.execute("DROP TABLE IF EXISTS conversation_digests")
