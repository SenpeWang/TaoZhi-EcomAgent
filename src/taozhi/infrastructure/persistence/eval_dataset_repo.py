"""评测数据集、规范化用例与不可变内容快照 SQL 仓储。"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any

from psycopg.types.json import Jsonb

from taozhi.domain.evaluation_modes import SUITE_CASE_ID_FIELDS
from taozhi.infrastructure.persistence.database import fetch_all, fetch_one

_SNAPSHOT_COLUMNS = (
    "snapshot_id, tenant_id, eval_kind, dataset_version, primary_dataset_id, bundle_sha256, "
    "case_count, files, metadata, created_at"
)
_DATASET_AGG = """
    count(r.run_id) AS batch_count, max(r.created_at) AS last_run_at,
    avg(r.pass_rate) AS avg_pass_rate, max(r.pass_rate) AS best_pass_rate,
    COALESCE(sum(CASE WHEN r.gate_passed THEN 1 ELSE 0 END), 0) AS passed_batches
"""
_DATASET_COLUMNS = (
    "d.dataset_id, d.name, d.eval_kind, d.version, d.description, d.source, d.suite, "
    "d.status, d.source_corpus_sha256, d.content_sha256, d.case_count, d.metadata"
)


def _case_sha256(case: Any) -> str:
    """对用例定义求规范化 SHA256 摘要。"""
    raw = json.dumps(
        case, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return sha256(raw).hexdigest()


def _extract_case_metadata(case: dict, suite: str) -> dict:
    """提取用例标准标识与分面元数据。"""
    field = SUITE_CASE_ID_FIELDS.get(suite)
    if field is None:
        raise ValueError(f"未知数据集套件：{suite}")
    case_id = case.get(field)
    if not isinstance(case_id, str) or not case_id:
        raise ValueError(f"套件 {suite} 的用例缺少标识字段 {field}")
    return {
        "suite": suite,
        "case_id": case_id,
        "canonical_case_id": str(case.get("canonical_case_id") or case_id),
        "case_sha256": _case_sha256(case),
        "capability": str(case.get("capability") or ""),
        "category": str(case.get("category") or ""),
        "qtype": str(case.get("qtype") or ""),
        "difficulty": str(case.get("difficulty") or ""),
        "track": str(case.get("track") or ""),
    }


def datasets(
    conn: Any,
    tenant_id: str,
    owner_id: str | None,
    *,
    eval_kind: str | None = None,
    version: str | None = None,
    source_corpus_sha256: str | None = None,
    include_archived: bool = False,
) -> list[dict]:
    """按数据集版本汇总批次数量、最近批次与通过率，供评测中心目录展示。"""
    join_filter = "r.tenant_id=%s AND r.dataset_id=d.dataset_id"
    params: list[Any] = [tenant_id]
    if owner_id is not None:
        join_filter += " AND r.owner_id=%s"
        params.append(owner_id)
    filters = ["true" if include_archived else "d.status<>'archived'"]
    if eval_kind is not None:
        filters.append("d.eval_kind=%s")
        params.append(eval_kind)
    if version is not None:
        filters.append("d.version=%s")
        params.append(version)
    if source_corpus_sha256 is not None:
        filters.append("d.source_corpus_sha256=%s")
        params.append(source_corpus_sha256)
    where = "WHERE " + " AND ".join(filters)
    return fetch_all(
        conn,
        f"""
        SELECT {_DATASET_COLUMNS}, {_DATASET_AGG}
        FROM eval_datasets d
        LEFT JOIN eval_runs r ON {join_filter}
        {where}
        GROUP BY d.dataset_id, d.name, d.eval_kind, d.version, d.description, d.source, d.suite,
                 d.status, d.source_corpus_sha256, d.content_sha256, d.case_count, d.metadata
        ORDER BY (d.status = 'archived'), max(r.created_at) DESC NULLS LAST, d.version DESC, d.dataset_id
    """,
        tuple(params),
    )


def dataset_detail(conn: Any, tenant_id: str, owner_id: str | None, dataset_id: str) -> dict | None:
    """读取指定数据集版本的元数据、用例清单与批次汇总。"""
    join_filter = "r.tenant_id=%s AND r.dataset_id=d.dataset_id"
    params: list[Any] = [tenant_id]
    if owner_id is not None:
        join_filter += " AND r.owner_id=%s"
        params.append(owner_id)
    params.append(dataset_id)
    return fetch_one(
        conn,
        f"""
        SELECT {_DATASET_COLUMNS}, {_DATASET_AGG}
        FROM eval_datasets d
        LEFT JOIN eval_runs r ON {join_filter}
        WHERE d.dataset_id=%s
        GROUP BY d.dataset_id, d.name, d.eval_kind, d.version, d.description, d.source, d.suite,
                 d.status, d.source_corpus_sha256, d.content_sha256, d.case_count, d.metadata
    """,
        tuple(params),
    )


def dataset_row(conn: Any, dataset_id: str) -> dict | None:
    """按主键读取数据集版本登记行（跨租户资产，用于入库与触发校验）。"""
    return fetch_one(
        conn, f"SELECT {_DATASET_COLUMNS} FROM eval_datasets d WHERE d.dataset_id=%s", (dataset_id,)
    )


def dataset_row_lock(conn: Any, dataset_id: str) -> None:
    """锁定数据集登记行，串行化同一数据集的运行序号分配。"""
    conn.execute("SELECT 1 FROM eval_datasets WHERE dataset_id=%s FOR UPDATE", (dataset_id,))


def dataset_cases(conn: Any, dataset_id: str, *, suite: str | None = None) -> list[dict]:
    """按数据集编号读取规范化用例明细（按套件与序号排序）。"""
    sql = (
        "SELECT dataset_id, suite, case_id, canonical_case_id, case_sha256, ordinal, "
        "capability, category, qtype, difficulty, track, case_payload "
        "FROM eval_dataset_cases WHERE dataset_id=%s"
    )
    params: list[Any] = [dataset_id]
    if suite is not None:
        sql += " AND suite=%s"
        params.append(suite)
    sql += " ORDER BY suite, ordinal, case_id"
    return fetch_all(conn, sql, tuple(params))


def replace_dataset_cases(conn: Any, dataset_id: str, suite: str, cases: list[dict]) -> int:
    """替换指定数据集与套件下的规范化用例明细行。"""
    conn.execute(
        "DELETE FROM eval_dataset_cases WHERE dataset_id=%s AND suite=%s", (dataset_id, suite)
    )
    if not cases:
        return 0
    rows = []
    for ordinal, case in enumerate(cases):
        meta = _extract_case_metadata(case, suite)
        rows.append(
            (
                dataset_id,
                suite,
                meta["case_id"],
                meta["canonical_case_id"],
                meta["case_sha256"],
                ordinal,
                meta["capability"],
                meta["category"],
                meta["qtype"],
                meta["difficulty"],
                meta["track"],
                Jsonb(case),
            )
        )
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO eval_dataset_cases"
            "(dataset_id, suite, case_id, canonical_case_id, case_sha256, ordinal, "
            "capability, category, qtype, difficulty, track, case_payload) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (dataset_id, suite, case_id) DO UPDATE SET "
            "canonical_case_id=EXCLUDED.canonical_case_id, case_sha256=EXCLUDED.case_sha256, "
            "ordinal=EXCLUDED.ordinal, capability=EXCLUDED.capability, category=EXCLUDED.category, "
            "qtype=EXCLUDED.qtype, difficulty=EXCLUDED.difficulty, track=EXCLUDED.track, "
            "case_payload=EXCLUDED.case_payload",
            rows,
        )
    return len(rows)


def upsert_dataset(conn: Any, dataset: dict) -> dict:
    """幂等登记数据集版本；已有行只补齐缺失内容，不覆盖已登记描述与用例。"""
    status = dataset.get("status") or "frozen"
    suite = dataset.get("suite") or ""
    row = fetch_one(
        conn,
        """
        INSERT INTO eval_datasets(dataset_id, name, eval_kind, version, description, source, suite,
                                  status, source_corpus_sha256, content_sha256, case_count,
                                  metadata, schema_version)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (dataset_id) DO UPDATE SET
            case_count=GREATEST(eval_datasets.case_count, EXCLUDED.case_count),
            description=CASE WHEN eval_datasets.description='' THEN EXCLUDED.description ELSE eval_datasets.description END,
            source_corpus_sha256=CASE WHEN eval_datasets.source_corpus_sha256='' THEN EXCLUDED.source_corpus_sha256 ELSE eval_datasets.source_corpus_sha256 END,
            content_sha256=CASE WHEN eval_datasets.content_sha256='' THEN EXCLUDED.content_sha256 ELSE eval_datasets.content_sha256 END,
            metadata=eval_datasets.metadata || EXCLUDED.metadata,
            updated_at=now()
        RETURNING dataset_id, name, eval_kind, version, description, source, suite, status,
                  source_corpus_sha256, content_sha256, case_count, metadata
    """,
        (
            dataset["dataset_id"],
            dataset["name"],
            dataset["eval_kind"],
            dataset["version"],
            dataset.get("description") or "",
            dataset.get("source") or "live",
            suite,
            status,
            dataset.get("source_corpus_sha256") or "",
            dataset.get("content_sha256") or "",
            int(dataset.get("case_count") or 0),
            Jsonb(dataset.get("metadata") or {}),
            int(dataset.get("schema_version") or 1),
        ),
    )
    cases_for_table = dataset.get("cases") or []
    if cases_for_table:
        existing_count = fetch_one(
            conn,
            "SELECT count(*) AS n FROM eval_dataset_cases WHERE dataset_id=%s",
            (row["dataset_id"],),
        )["n"]
        if existing_count == 0:
            replace_dataset_cases(conn, row["dataset_id"], row["suite"], cases_for_table)
    return row


def dataset_run_count(conn: Any, dataset_id: str) -> int:
    """统计引用指定数据集的评测批次数量。"""
    row = fetch_one(conn, "SELECT count(*) AS n FROM eval_runs WHERE dataset_id=%s", (dataset_id,))
    return int((row or {}).get("n") or 0)


def update_dataset_status(conn: Any, dataset_id: str, status: str) -> None:
    """更新数据集生命周期状态。"""
    conn.execute(
        "UPDATE eval_datasets SET status=%s, updated_at=now() WHERE dataset_id=%s",
        (status, dataset_id),
    )


def dataset_snapshot_row(conn: Any, tenant_id: str, snapshot_id: str) -> dict | None:
    """按主键读取租户内的数据集内容快照元信息。"""
    return fetch_one(
        conn,
        f"SELECT {_SNAPSHOT_COLUMNS} FROM eval_dataset_snapshots "
        "WHERE tenant_id=%s AND snapshot_id=%s",
        (tenant_id, snapshot_id),
    )


def dataset_snapshot_by_bundle(
    conn: Any, tenant_id: str, eval_kind: str, dataset_version: str, bundle_sha256: str
) -> dict | None:
    """按内容摘要读取同一租户、类型与版本下已存在的快照，用于幂等复用。"""
    return fetch_one(
        conn,
        f"SELECT {_SNAPSHOT_COLUMNS} FROM eval_dataset_snapshots "
        "WHERE tenant_id=%s AND eval_kind=%s AND dataset_version=%s "
        "AND bundle_sha256=%s",
        (tenant_id, eval_kind, dataset_version, bundle_sha256),
    )


def dataset_snapshot_cases(conn: Any, tenant_id: str, snapshot_id: str) -> list[dict]:
    """读取快照下的全部原始用例（按套件与序号排序）。"""
    return fetch_all(
        conn,
        """
        SELECT c.suite, c.case_id, c.canonical_case_id, c.case_sha256, c.ordinal,
               c.capability, c.category, c.difficulty, c.track, c.case_payload
        FROM eval_dataset_snapshot_cases c
        JOIN eval_dataset_snapshots s ON s.snapshot_id=c.snapshot_id
        WHERE s.tenant_id=%s AND c.snapshot_id=%s
        ORDER BY c.suite, c.ordinal, c.case_id
    """,
        (tenant_id, snapshot_id),
    )


def dataset_version_rows(conn: Any, eval_kind: str, dataset_version: str) -> list[dict]:
    """读取某评测类型与版本下全部已登记数据集套件行。"""
    return fetch_all(
        conn,
        """
        SELECT dataset_id, suite, content_sha256, source_corpus_sha256, status,
               case_count, metadata
        FROM eval_datasets
        WHERE eval_kind=%s AND version=%s
        ORDER BY dataset_id
    """,
        (eval_kind, dataset_version),
    )


def insert_dataset_snapshot(
    conn: Any,
    *,
    snapshot_id: str,
    tenant_id: str,
    eval_kind: str,
    dataset_version: str,
    primary_dataset_id: str,
    bundle_sha256: str,
    case_count: int,
    files: dict,
    metadata: dict,
    actor_id: str,
) -> None:
    """幂等写入数据集内容快照元信息（并发冲突时跳过）。"""
    conn.execute(
        "INSERT INTO eval_dataset_snapshots"
        "(snapshot_id, tenant_id, eval_kind, dataset_version, primary_dataset_id, bundle_sha256, "
        "case_count, files, metadata, created_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (tenant_id, eval_kind, dataset_version, bundle_sha256) DO NOTHING",
        (
            snapshot_id,
            tenant_id,
            eval_kind,
            dataset_version,
            primary_dataset_id,
            bundle_sha256,
            case_count,
            Jsonb(files),
            Jsonb(metadata),
            actor_id,
        ),
    )


def insert_dataset_snapshot_cases(conn: Any, items: list[dict]) -> None:
    """批量写入快照用例明细；重复用例按主键跳过。

    Args:
        conn: 数据库连接。
        items: 用例明细，每项含 snapshot_id、suite、case_id、case_sha256、ordinal、case_payload 及可选分面字段。
    """
    if not items:
        return
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO eval_dataset_snapshot_cases"
            "(snapshot_id, suite, case_id, canonical_case_id, case_sha256, ordinal, "
            "capability, category, difficulty, track, case_payload) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            [
                (
                    item["snapshot_id"],
                    item["suite"],
                    item["case_id"],
                    item.get("canonical_case_id") or item["case_id"],
                    item["case_sha256"],
                    item["ordinal"],
                    item.get("capability") or "",
                    item.get("category") or "",
                    item.get("difficulty") or "",
                    item.get("track") or "",
                    Jsonb(item["case_payload"]),
                )
                for item in items
            ],
        )
