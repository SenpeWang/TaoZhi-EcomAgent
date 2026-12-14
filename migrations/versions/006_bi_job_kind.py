"""为智能问数增加独立任务类型 bi 并绑定指标来源与轨迹索引。"""

from __future__ import annotations

from alembic import op

revision = "006_bi_job_kind"
down_revision = "005_production_rag_and_memory"
branch_labels = None
depends_on = None

_UPGRADE_SQL = """
ALTER TABLE public.jobs
    DROP CONSTRAINT IF EXISTS jobs_kind_check;

ALTER TABLE public.jobs
    ADD CONSTRAINT jobs_kind_check
    CHECK ((kind = ANY (ARRAY['ask'::text, 'bi'::text, 'ingest'::text, 'research'::text, 'evaluation'::text])));

ALTER TABLE public.jobs
    DROP CONSTRAINT IF EXISTS jobs_bi_requires_metric_source;

ALTER TABLE public.jobs
    ADD CONSTRAINT jobs_bi_requires_metric_source
    CHECK (((kind <> 'bi'::text) OR (jsonb_typeof((result -> 'data'::text)) IS DISTINCT FROM 'object'::text) OR (sources @> '[{"kind": "metric"}]'::jsonb)));

DROP INDEX IF EXISTS public.idx_jobs_trace_page;

CREATE INDEX idx_jobs_trace_page
    ON public.jobs USING btree (tenant_id, created_at DESC, id DESC)
    WHERE (kind = ANY (ARRAY['ask'::text, 'bi'::text, 'research'::text]));
"""

_DOWNGRADE_SQL = """
DROP INDEX IF EXISTS public.idx_jobs_trace_page;

CREATE INDEX idx_jobs_trace_page
    ON public.jobs USING btree (tenant_id, created_at DESC, id DESC)
    WHERE (kind = ANY (ARRAY['ask'::text, 'research'::text]));

ALTER TABLE public.jobs
    DROP CONSTRAINT IF EXISTS jobs_bi_requires_metric_source;

ALTER TABLE public.jobs
    ADD CONSTRAINT jobs_bi_requires_metric_source
    CHECK (((kind <> 'ask'::text) OR (jsonb_typeof((result -> 'data'::text)) IS DISTINCT FROM 'object'::text) OR (sources @> '[{"kind": "metric"}]'::jsonb)));

ALTER TABLE public.jobs
    DROP CONSTRAINT IF EXISTS jobs_kind_check;

ALTER TABLE public.jobs
    ADD CONSTRAINT jobs_kind_check
    CHECK ((kind = ANY (ARRAY['ask'::text, 'ingest'::text, 'research'::text, 'evaluation'::text])));
"""


def upgrade() -> None:
    """扩展 jobs.kind 约束与轨迹索引以支持独立的智能问数任务类型 bi。"""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """回滚 bi 任务类型约束与轨迹索引改动。"""
    op.execute(_DOWNGRADE_SQL)
