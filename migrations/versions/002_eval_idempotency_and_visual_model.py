"""补充评测中心幂等性、用例存储解耦、生命周期状态与多维可视化字段。"""

from __future__ import annotations

from alembic import op

revision = "002_eval_idempotency_and_visual_model"
down_revision = "001_baseline"
branch_labels = None
depends_on = None

_UPGRADE_SQL = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'alembic_version'
          AND column_name = 'version_num'
          AND character_maximum_length < 64
    ) THEN
        ALTER TABLE public.alembic_version ALTER COLUMN version_num TYPE character varying(64);
    END IF;
END $$;

ALTER TABLE public.eval_datasets
    ADD COLUMN IF NOT EXISTS source_corpus_sha256 text NOT NULL DEFAULT '';
ALTER TABLE public.eval_datasets
    ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'frozen';

CREATE INDEX IF NOT EXISTS idx_eval_datasets_corpus
    ON public.eval_datasets USING btree (eval_kind, source_corpus_sha256);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'eval_datasets_status_check'
          AND conrelid = 'public.eval_datasets'::regclass
    ) THEN
        ALTER TABLE public.eval_datasets
            ADD CONSTRAINT eval_datasets_status_check
            CHECK (status IN ('draft', 'frozen', 'archived'));
    END IF;
END $$;

UPDATE public.eval_datasets
SET status = CASE WHEN archived THEN 'archived' ELSE 'frozen' END;

CREATE TABLE IF NOT EXISTS public.eval_dataset_cases (
    dataset_id text NOT NULL REFERENCES public.eval_datasets(dataset_id) ON DELETE CASCADE,
    suite text NOT NULL,
    case_id text NOT NULL,
    canonical_case_id text NOT NULL DEFAULT '',
    case_sha256 text NOT NULL,
    ordinal integer NOT NULL DEFAULT 0,
    capability text NOT NULL DEFAULT '',
    category text NOT NULL DEFAULT '',
    qtype text NOT NULL DEFAULT '',
    difficulty text NOT NULL DEFAULT '',
    track text NOT NULL DEFAULT '',
    case_payload jsonb NOT NULL,
    CONSTRAINT eval_dataset_cases_pkey PRIMARY KEY (dataset_id, suite, case_id)
);

CREATE INDEX IF NOT EXISTS idx_eval_dataset_cases_canonical
    ON public.eval_dataset_cases USING btree (canonical_case_id);
CREATE INDEX IF NOT EXISTS idx_eval_dataset_cases_facets
    ON public.eval_dataset_cases USING btree (dataset_id, capability, difficulty, track);

ALTER TABLE public.eval_dataset_snapshot_cases
    ADD COLUMN IF NOT EXISTS canonical_case_id text NOT NULL DEFAULT '';
ALTER TABLE public.eval_dataset_snapshot_cases
    ADD COLUMN IF NOT EXISTS capability text NOT NULL DEFAULT '';
ALTER TABLE public.eval_dataset_snapshot_cases
    ADD COLUMN IF NOT EXISTS category text NOT NULL DEFAULT '';
ALTER TABLE public.eval_dataset_snapshot_cases
    ADD COLUMN IF NOT EXISTS difficulty text NOT NULL DEFAULT '';
ALTER TABLE public.eval_dataset_snapshot_cases
    ADD COLUMN IF NOT EXISTS track text NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_eval_snapshot_cases_canonical
    ON public.eval_dataset_snapshot_cases USING btree (canonical_case_id);

ALTER TABLE public.eval_case_results
    ADD COLUMN IF NOT EXISTS canonical_case_id text NOT NULL DEFAULT '';
ALTER TABLE public.eval_case_results
    ADD COLUMN IF NOT EXISTS capability text NOT NULL DEFAULT '';
ALTER TABLE public.eval_case_results
    ADD COLUMN IF NOT EXISTS difficulty text NOT NULL DEFAULT '';
ALTER TABLE public.eval_case_results
    ADD COLUMN IF NOT EXISTS track text NOT NULL DEFAULT '';
ALTER TABLE public.eval_case_results
    ADD COLUMN IF NOT EXISTS error_kind text NOT NULL DEFAULT '';
ALTER TABLE public.eval_case_results
    ADD COLUMN IF NOT EXISTS metric_scores jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS idx_eval_case_results_canonical
    ON public.eval_case_results USING btree (tenant_id, canonical_case_id, run_id);
CREATE INDEX IF NOT EXISTS idx_eval_case_results_facets
    ON public.eval_case_results USING btree (tenant_id, run_id, capability, difficulty, track);

ALTER TABLE public.eval_runs
    ADD COLUMN IF NOT EXISTS metric_schema_version integer;

ALTER TABLE public.eval_audit_logs
    DROP CONSTRAINT IF EXISTS eval_audit_logs_action_check;
ALTER TABLE public.eval_audit_logs
    ADD CONSTRAINT eval_audit_logs_action_check
    CHECK ((action = ANY (ARRAY[
        'register_dataset'::text,
        'register_profile'::text,
        'trigger_run'::text,
        'publish_run'::text,
        'set_baseline'::text,
        'purge_data'::text,
        'migrate_dataset_versions'::text,
        'update_dataset_status'::text
    ])));
"""

_DOWNGRADE_SQL = """
ALTER TABLE public.eval_audit_logs
    DROP CONSTRAINT IF EXISTS eval_audit_logs_action_check;
ALTER TABLE public.eval_audit_logs
    ADD CONSTRAINT eval_audit_logs_action_check
    CHECK ((action = ANY (ARRAY[
        'register_dataset'::text,
        'register_profile'::text,
        'trigger_run'::text,
        'publish_run'::text,
        'set_baseline'::text,
        'purge_data'::text,
        'migrate_dataset_versions'::text
    ])));

ALTER TABLE public.eval_runs
    DROP COLUMN IF EXISTS metric_schema_version;

DROP INDEX IF EXISTS public.idx_eval_case_results_facets;
DROP INDEX IF EXISTS public.idx_eval_case_results_canonical;
ALTER TABLE public.eval_case_results
    DROP COLUMN IF EXISTS metric_scores,
    DROP COLUMN IF EXISTS error_kind,
    DROP COLUMN IF EXISTS track,
    DROP COLUMN IF EXISTS difficulty,
    DROP COLUMN IF EXISTS capability,
    DROP COLUMN IF EXISTS canonical_case_id;

DROP INDEX IF EXISTS public.idx_eval_snapshot_cases_canonical;
ALTER TABLE public.eval_dataset_snapshot_cases
    DROP COLUMN IF EXISTS track,
    DROP COLUMN IF EXISTS difficulty,
    DROP COLUMN IF EXISTS category,
    DROP COLUMN IF EXISTS capability,
    DROP COLUMN IF EXISTS canonical_case_id;

DROP INDEX IF EXISTS public.idx_eval_dataset_cases_facets;
DROP INDEX IF EXISTS public.idx_eval_dataset_cases_canonical;
DROP TABLE IF EXISTS public.eval_dataset_cases;

ALTER TABLE public.eval_datasets
    DROP CONSTRAINT IF EXISTS eval_datasets_status_check;
DROP INDEX IF EXISTS public.idx_eval_datasets_corpus;
ALTER TABLE public.eval_datasets
    DROP COLUMN IF EXISTS status,
    DROP COLUMN IF EXISTS source_corpus_sha256;
"""


def upgrade() -> None:
    """升级评测数据模型以支持幂等键、独立用例表、生命周期状态与分面分析。"""
    op.get_bind().exec_driver_sql(_UPGRADE_SQL)


def downgrade() -> None:
    """回滚评测模型增量字段、索引与独立用例表。"""
    op.get_bind().exec_driver_sql(_DOWNGRADE_SQL)
