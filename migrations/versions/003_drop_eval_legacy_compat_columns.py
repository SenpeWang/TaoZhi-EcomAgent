"""移除评测数据集表的历史兼容列（cases_payload 与 archived），先回填用例与状态。"""

from __future__ import annotations

import json
from hashlib import sha256

import sqlalchemy as sa
from alembic import op

revision = "003_drop_eval_legacy_compat_columns"
down_revision = "002_eval_idempotency_and_visual_model"
branch_labels = None
depends_on = None

_UPGRADE_DROP_SQL = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'eval_datasets'
          AND column_name = 'archived'
    ) THEN
        UPDATE public.eval_datasets
        SET status = 'archived'
        WHERE archived = true AND status <> 'archived';
    END IF;
END $$;

ALTER TABLE public.eval_datasets
    DROP COLUMN IF EXISTS cases_payload,
    DROP COLUMN IF EXISTS archived;
"""

_DOWNGRADE_SQL = """
ALTER TABLE public.eval_datasets
    ADD COLUMN IF NOT EXISTS archived boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS cases_payload jsonb NOT NULL DEFAULT '[]'::jsonb;

UPDATE public.eval_datasets
SET archived = (status = 'archived');

UPDATE public.eval_datasets d
SET cases_payload = agg.cases
FROM (
    SELECT dataset_id,
           jsonb_agg(case_payload ORDER BY ordinal, suite, case_id) AS cases
    FROM public.eval_dataset_cases
    GROUP BY dataset_id
) agg
WHERE d.dataset_id = agg.dataset_id;
"""


def _canonical_case_sha256(case: dict) -> str:
    """使用与运行期一致的规范化 JSON 摘要算法计算用例 sha256。"""
    raw = json.dumps(
        case,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return sha256(raw).hexdigest()


def _legacy_case_id(elem: dict, suite: str) -> str | None:
    """按套件 schema 提取历史用例编号，历史脏数据仅在迁移回填时兜底。"""
    preferred = elem.get("case_id") if suite == "rag_core" else elem.get("id")
    if isinstance(preferred, str) and preferred:
        return preferred
    fallback = elem.get("case_id") or elem.get("id")
    if isinstance(fallback, str) and fallback:
        return fallback
    return None


def upgrade() -> None:
    """用 Python 规范化摘要回填历史内联用例与归档状态，并删除兼容列。"""
    bind = op.get_bind()
    has_cases_payload = (
        bind.execute(
            sa.text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'eval_datasets'
          AND column_name = 'cases_payload'
    """)
        ).first()
        is not None
    )
    if has_cases_payload:
        rows = (
            bind.execute(
                sa.text("""
            SELECT dataset_id, suite, cases_payload
            FROM public.eval_datasets
            WHERE jsonb_typeof(cases_payload) = 'array'
              AND jsonb_array_length(cases_payload) > 0
        """)
            )
            .mappings()
            .all()
        )
        insert_rows: list[dict] = []
        for row in rows:
            payload = row["cases_payload"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            if not isinstance(payload, list):
                continue
            suite = str(row["suite"] or "")
            for ordinal, elem in enumerate(payload):
                if not isinstance(elem, dict):
                    continue
                case_id = _legacy_case_id(elem, suite)
                if not case_id:
                    continue
                insert_rows.append(
                    {
                        "dataset_id": row["dataset_id"],
                        "suite": suite,
                        "case_id": case_id,
                        "canonical_case_id": str(elem.get("canonical_case_id") or case_id),
                        "case_sha256": _canonical_case_sha256(elem),
                        "ordinal": ordinal,
                        "capability": str(elem.get("capability") or ""),
                        "category": str(elem.get("category") or ""),
                        "qtype": str(elem.get("qtype") or ""),
                        "difficulty": str(elem.get("difficulty") or ""),
                        "track": str(elem.get("track") or ""),
                        "case_payload": json.dumps(elem, ensure_ascii=False, allow_nan=False),
                    }
                )
        if insert_rows:
            bind.execute(
                sa.text("""
                INSERT INTO public.eval_dataset_cases (
                    dataset_id, suite, case_id, canonical_case_id, case_sha256,
                    ordinal, capability, category, qtype, difficulty, track, case_payload
                )
                VALUES (
                    :dataset_id, :suite, :case_id, :canonical_case_id, :case_sha256,
                    :ordinal, :capability, :category, :qtype, :difficulty, :track,
                    CAST(:case_payload AS jsonb)
                )
                ON CONFLICT DO NOTHING
            """),
                insert_rows,
            )
    bind.exec_driver_sql(_UPGRADE_DROP_SQL)


def downgrade() -> None:
    """恢复 eval_datasets 的 archived 与 cases_payload 兼容列并无损回填。"""
    op.get_bind().exec_driver_sql(_DOWNGRADE_SQL)
