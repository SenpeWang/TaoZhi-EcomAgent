"""文档类型标记：区分业务知识文档与评测夹具，供知识库列表过滤。"""
from __future__ import annotations

from alembic import op


revision = "028_document_kind"
down_revision = "027_research_task_board"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """新增文档类型列并按编号回填评测夹具。"""
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS doc_kind VARCHAR(32) NOT NULL DEFAULT 'business'")
    op.execute("UPDATE documents SET doc_kind='eval_fixture' WHERE id LIKE 'SYN\\_%'")
    op.execute("CREATE INDEX IF NOT EXISTS idx_documents_doc_kind ON documents(tenant_id, doc_kind)")


def downgrade() -> None:
    """移除文档类型列与索引。"""
    op.execute("DROP INDEX IF EXISTS idx_documents_doc_kind")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS doc_kind")