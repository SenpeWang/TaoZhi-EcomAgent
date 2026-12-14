"""清理历史归档运行态残留：删除 legacy_archive 表并收紧任务状态与评测模式约束。"""

from __future__ import annotations

from alembic import op

revision = "004_drop_legacy_runtime_artifacts"
down_revision = "003_drop_eval_legacy_compat_columns"
branch_labels = None
depends_on = None

_UPGRADE_SQL = """
DROP TABLE IF EXISTS public.legacy_archive CASCADE;

UPDATE public.jobs
SET state = 'cancelled'
WHERE state = 'legacy';

ALTER TABLE public.jobs
    DROP CONSTRAINT IF EXISTS jobs_state_check;
ALTER TABLE public.jobs
    ADD CONSTRAINT jobs_state_check
    CHECK ((state = ANY (ARRAY[
        'queued'::text,
        'running'::text,
        'review'::text,
        'completed'::text,
        'cancelled'::text,
        'failed'::text,
        'rejected'::text
    ])));

DELETE FROM public.eval_audit_logs
WHERE action = 'migrate_dataset_versions';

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
        'update_dataset_status'::text
    ])));

WITH partition_max AS (
    SELECT
        tenant_id,
        dataset_id,
        eval_kind,
        scope,
        COALESCE(MAX(run_seq), 0) AS max_seq
    FROM public.eval_runs
    GROUP BY tenant_id, dataset_id, eval_kind, scope
),
conflicting_runs AS (
    SELECT
        r.ctid,
        m.max_seq + row_number() OVER (
            PARTITION BY r.tenant_id, r.dataset_id, r.eval_kind, r.scope
            ORDER BY r.created_at, r.run_id
        ) AS next_seq
    FROM public.eval_runs AS r
    JOIN partition_max AS m
      ON r.tenant_id = m.tenant_id
     AND r.dataset_id IS NOT DISTINCT FROM m.dataset_id
     AND r.eval_kind = m.eval_kind
     AND r.scope = m.scope
    WHERE r.mode <> 'live'
      AND r.run_seq IS NOT NULL
      AND EXISTS (
          SELECT 1
          FROM public.eval_runs AS other_r
          WHERE other_r.ctid <> r.ctid
            AND other_r.tenant_id = r.tenant_id
            AND other_r.dataset_id IS NOT DISTINCT FROM r.dataset_id
            AND other_r.eval_kind = r.eval_kind
            AND other_r.scope = r.scope
            AND other_r.run_seq = r.run_seq
      )
)
UPDATE public.eval_runs AS r
SET run_seq = c.next_seq
FROM conflicting_runs AS c
WHERE r.ctid = c.ctid;

UPDATE public.eval_runs
SET mode = 'live'
WHERE mode <> 'live';

WITH ranked_active_baselines AS (
    SELECT
        ctid,
        row_number() OVER (
            PARTITION BY tenant_id, eval_kind, dataset_version, scope
            ORDER BY (mode = 'live') DESC, created_at DESC, baseline_id DESC
        ) AS rn
    FROM public.eval_baselines
    WHERE active
)
UPDATE public.eval_baselines AS b
SET active = false,
    superseded_at = COALESCE(b.superseded_at, now())
FROM ranked_active_baselines AS r
WHERE b.ctid = r.ctid
  AND r.rn > 1;

UPDATE public.eval_baselines
SET mode = 'live'
WHERE mode <> 'live';

UPDATE public.eval_datasets
SET source = 'live'
WHERE source <> 'live';

ALTER TABLE public.eval_baselines
    DROP CONSTRAINT IF EXISTS eval_baselines_mode_check;
ALTER TABLE public.eval_baselines
    ADD CONSTRAINT eval_baselines_mode_check
    CHECK ((mode = ANY (ARRAY['live'::text])));

ALTER TABLE public.eval_datasets
    DROP CONSTRAINT IF EXISTS eval_datasets_source_check;
ALTER TABLE public.eval_datasets
    ADD CONSTRAINT eval_datasets_source_check
    CHECK ((source = ANY (ARRAY['live'::text])));

ALTER TABLE public.eval_runs
    DROP CONSTRAINT IF EXISTS eval_runs_mode_check;
ALTER TABLE public.eval_runs
    ADD CONSTRAINT eval_runs_mode_check
    CHECK ((mode = ANY (ARRAY['live'::text])));
"""

_DOWNGRADE_SQL = """
CREATE TABLE IF NOT EXISTS public.legacy_archive (
    source text NOT NULL,
    source_id text NOT NULL,
    tenant_id text NOT NULL,
    record jsonb NOT NULL,
    imported_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT legacy_archive_pkey PRIMARY KEY (source, source_id),
    CONSTRAINT legacy_archive_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id)
);

ALTER TABLE public.jobs
    DROP CONSTRAINT IF EXISTS jobs_state_check;
ALTER TABLE public.jobs
    ADD CONSTRAINT jobs_state_check
    CHECK ((state = ANY (ARRAY[
        'queued'::text,
        'running'::text,
        'review'::text,
        'completed'::text,
        'cancelled'::text,
        'failed'::text,
        'rejected'::text,
        'legacy'::text
    ])));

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

ALTER TABLE public.eval_baselines
    DROP CONSTRAINT IF EXISTS eval_baselines_mode_check;
ALTER TABLE public.eval_baselines
    ADD CONSTRAINT eval_baselines_mode_check
    CHECK ((mode = ANY (ARRAY['live'::text, 'synthetic_trace_regrade'::text])));

ALTER TABLE public.eval_datasets
    DROP CONSTRAINT IF EXISTS eval_datasets_source_check;
ALTER TABLE public.eval_datasets
    ADD CONSTRAINT eval_datasets_source_check
    CHECK ((source = ANY (ARRAY['live'::text, 'synthetic_trace_regrade'::text])));

ALTER TABLE public.eval_runs
    DROP CONSTRAINT IF EXISTS eval_runs_mode_check;
ALTER TABLE public.eval_runs
    ADD CONSTRAINT eval_runs_mode_check
    CHECK ((mode = ANY (ARRAY['live'::text, 'synthetic_trace_regrade'::text])));
"""


def upgrade() -> None:
    """删除 legacy_archive 表并将任务状态与评测模式/审计约束收紧至现行枚举。"""
    op.get_bind().exec_driver_sql(_UPGRADE_SQL)


def downgrade() -> None:
    """恢复 legacy_archive 表及历史任务状态、评测模式与审计动作约束。"""
    op.get_bind().exec_driver_sql(_DOWNGRADE_SQL)
