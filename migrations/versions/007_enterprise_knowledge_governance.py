"""增加企业知识文档时效与渠道分类字段、问答反馈表及知识缺口治理表。"""

from __future__ import annotations

from alembic import op

revision = "007_enterprise_knowledge_governance"
down_revision = "006_bi_job_kind"
branch_labels = None
depends_on = None

_UPGRADE_SQL = """
ALTER TABLE public.documents
    ADD COLUMN IF NOT EXISTS lifecycle_status TEXT NOT NULL DEFAULT 'active',
    ADD COLUMN IF NOT EXISTS effective_from DATE,
    ADD COLUMN IF NOT EXISTS expires_at DATE,
    ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT '';

ALTER TABLE public.documents
    DROP CONSTRAINT IF EXISTS documents_lifecycle_status_check;

ALTER TABLE public.documents
    ADD CONSTRAINT documents_lifecycle_status_check
    CHECK ((lifecycle_status = ANY (ARRAY['active'::text, 'superseded'::text, 'expired'::text])));

ALTER TABLE public.documents
    DROP CONSTRAINT IF EXISTS documents_effective_range_check;

ALTER TABLE public.documents
    ADD CONSTRAINT documents_effective_range_check
    CHECK (((expires_at IS NULL) OR (effective_from IS NULL) OR (expires_at >= effective_from)));

CREATE INDEX IF NOT EXISTS idx_documents_governance
    ON public.documents (tenant_id, state, lifecycle_status, expires_at);

CREATE TABLE IF NOT EXISTS public.knowledge_feedback (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES public.jobs(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    rating TEXT NOT NULL CHECK (rating IN ('helpful', 'unhelpful')),
    reason TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (job_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_feedback_tenant_rating
    ON public.knowledge_feedback (tenant_id, rating, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.knowledge_gap_resolutions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    question_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'resolved', 'ignored')),
    linked_document_id TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, question_fingerprint)
);
"""

_DOWNGRADE_SQL = """
DROP TABLE IF EXISTS public.knowledge_gap_resolutions;
DROP TABLE IF EXISTS public.knowledge_feedback;
DROP INDEX IF EXISTS public.idx_documents_governance;

ALTER TABLE public.documents
    DROP CONSTRAINT IF EXISTS documents_effective_range_check;

ALTER TABLE public.documents
    DROP CONSTRAINT IF EXISTS documents_lifecycle_status_check;

ALTER TABLE public.documents
    DROP COLUMN IF EXISTS category,
    DROP COLUMN IF EXISTS channel,
    DROP COLUMN IF EXISTS expires_at,
    DROP COLUMN IF EXISTS effective_from,
    DROP COLUMN IF EXISTS lifecycle_status;
"""


def upgrade() -> None:
    """扩展 documents 时效与渠道分类治理字段，并创建问答反馈与知识缺口处理表。"""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """回滚知识治理字段、问答反馈表与知识缺口处理表。"""
    op.execute(_DOWNGRADE_SQL)
