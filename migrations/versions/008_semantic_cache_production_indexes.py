"""为语义缓存表补齐租户纪元列、命中统计列及 pgvector HNSW / JSONB GIN 索引。"""

from __future__ import annotations

from alembic import op

revision = "008_semantic_cache_production_indexes"
down_revision = "007_enterprise_knowledge_governance"
branch_labels = None
depends_on = None

_UPGRADE_SQL = """
ALTER TABLE public.semantic_cache_entries
    ADD COLUMN IF NOT EXISTS tenant_epoch INTEGER NOT NULL DEFAULT 0;

ALTER TABLE public.semantic_cache_entries
    ADD COLUMN IF NOT EXISTS hits INTEGER NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_semantic_cache_embedding_hnsw
    ON public.semantic_cache_entries USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_semantic_cache_doc_ids_gin
    ON public.semantic_cache_entries USING gin (doc_ids jsonb_path_ops);

CREATE INDEX IF NOT EXISTS idx_semantic_cache_tenant_epoch
    ON public.semantic_cache_entries (tenant_id, tenant_epoch);
"""

_DOWNGRADE_SQL = """
DROP INDEX IF EXISTS public.idx_semantic_cache_tenant_epoch;
DROP INDEX IF EXISTS public.idx_semantic_cache_doc_ids_gin;
DROP INDEX IF EXISTS public.idx_semantic_cache_embedding_hnsw;
ALTER TABLE public.semantic_cache_entries
    DROP COLUMN IF EXISTS hits;
ALTER TABLE public.semantic_cache_entries
    DROP COLUMN IF EXISTS tenant_epoch;
"""


def upgrade() -> None:
    """升级语义缓存表结构与向量/文档关联索引，支持多副本共享与按文档精准失效。"""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """回滚本版本新增的语义缓存列与索引。"""
    op.execute(_DOWNGRADE_SQL)
