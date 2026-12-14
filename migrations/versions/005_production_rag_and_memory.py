"""增加生产级 RAG 发布版本追踪、ES Outbox、语义缓存表及多副本长期记忆表。"""

from __future__ import annotations

from alembic import op

revision = "005_production_rag_and_memory"
down_revision = "004_drop_legacy_runtime_artifacts"
branch_labels = None
depends_on = None

_UPGRADE_SQL = """
ALTER TABLE public.documents
    ADD COLUMN IF NOT EXISTS published_version INTEGER;

UPDATE public.documents
SET published_version = current_version
WHERE state = 'published'
  AND published_version IS NULL;

CREATE TABLE IF NOT EXISTS public.es_sync_outbox (
    id BIGSERIAL PRIMARY KEY,
    document_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    op TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_es_sync_outbox_pending
    ON public.es_sync_outbox (status, next_retry_at);

CREATE TABLE IF NOT EXISTS public.semantic_cache_entries (
    entry_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    acl_scope_hash TEXT NOT NULL,
    model_tag TEXT NOT NULL,
    question_text TEXT NOT NULL,
    embedding vector(512) NOT NULL,
    response_payload JSONB NOT NULL,
    doc_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_semantic_cache_scope
    ON public.semantic_cache_entries (tenant_id, acl_scope_hash, model_tag, expires_at);

CREATE TABLE IF NOT EXISTS public.long_term_memory_facts (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.8,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ltm_facts_tenant
    ON public.long_term_memory_facts (tenant_id, subject);

CREATE TABLE IF NOT EXISTS public.long_term_memory_rules (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    evidence_excerpt TEXT NOT NULL DEFAULT '',
    source_run_id TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ltm_rules_tenant
    ON public.long_term_memory_rules (tenant_id, topic);
"""

_DOWNGRADE_SQL = """
DROP TABLE IF EXISTS public.long_term_memory_rules;
DROP TABLE IF EXISTS public.long_term_memory_facts;
DROP TABLE IF EXISTS public.semantic_cache_entries;
DROP TABLE IF EXISTS public.es_sync_outbox;
ALTER TABLE public.documents
    DROP COLUMN IF EXISTS published_version;
"""


def upgrade() -> None:
    """执行生产级 RAG、ES Outbox、语义缓存与长期记忆表的增量 DDL。"""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """回滚本版本新增的列、Outbox 与多副本持久化表。"""
    op.execute(_DOWNGRADE_SQL)
