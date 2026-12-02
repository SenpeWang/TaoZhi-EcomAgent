#!/usr/bin/env python3
"""知识文档原件审查与回填：确认每份文档都能按原始格式展示。

用法（项目根目录）：
  PYTHONPATH=.:src .venv/bin/python scripts/document_originals.py --audit
  PYTHONPATH=.:src .venv/bin/python scripts/document_originals.py --backfill
  PYTHONPATH=.:src .venv/bin/python scripts/document_originals.py --backfill --dry-run
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import yaml

from evals import runtime_snapshot
from evals.dataset import parsing

from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import job_repo
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DEFAULT_REPORT = ROOT / "data" / "reports" / "document-originals-audit.json"


def resolve_tenant(conn, code: str) -> dict:
    """按租户编码读取租户记录。"""
    row = fetch_one(conn, "SELECT id, code FROM tenants WHERE code=%s", (code,))
    if row is None:
        raise SystemExit(f"租户不存在：{code}")
    return row


def parsing_originals() -> dict[str, tuple[bytes, str]]:
    """按当前数据集规格重建解析夹具原件的字节内容。"""
    version = runtime_snapshot.current_dataset_version("rag")
    spec = ROOT / "evals" / "dataset" / "spec_v3"
    if not version.startswith(("rag_v3", "rag_v4")) or not (spec / "parsing.yaml").is_file():
        return {}
    entries = yaml.safe_load((spec / "parsing.yaml").read_text(encoding="utf-8")).get("documents", [])
    result: dict[str, tuple[bytes, str]] = {}
    with tempfile.TemporaryDirectory(prefix="doc-originals-") as tmp:
        for entry in entries:
            path, _ = parsing.build(entry, Path(tmp))
            mime = "application/pdf" if entry.get("format") == "pdf" else DOCX_MIME
            result[entry["doc_id"]] = (path.read_bytes(), mime)
    return result


def load_rows(conn, tenant_id: str) -> list[dict]:
    """读取租户下全部已发布文档的当前版本与切片统计。"""
    rows = fetch_all(
        conn,
        """SELECT d.id, d.title, d.state, d.current_version, v.blob_name, v.mime_type, v.body,
                  COALESCE(c.chunks, 0) AS chunks, COALESCE(c.embedded, 0) AS embedded
             FROM documents d
             JOIN document_versions v ON v.document_id=d.id AND v.version=d.current_version
             LEFT JOIN (
                  SELECT document_id, count(*) AS chunks, count(embedding) AS embedded
                    FROM chunks WHERE version=1 GROUP BY document_id
             ) c ON c.document_id=d.id
            WHERE d.tenant_id=%s AND d.state='published'
            ORDER BY d.id""",
        (tenant_id,),
    )
    return [dict(row) for row in rows]


def can_read_blob(store, tenant_id: str, blob_name: str | None) -> bool:
    """判断当前版本的归档原件是否可读。"""
    if not blob_name:
        return False
    try:
        store.open_blob(tenant_id, blob_name)
        return True
    except Exception:
        return False


def derive_original(row: dict, parsing_map: dict[str, tuple[bytes, str]]) -> tuple[bytes, str, str] | None:
    """按文档类型推导可归档的原件字节、MIME 与扩展名。"""
    if row["mime_type"] == "text/markdown":
        return row["body"].encode("utf-8"), "text/markdown", ".md"
    if row["id"] in parsing_map:
        data, mime = parsing_map[row["id"]]
        return data, mime, ".pdf" if mime == "application/pdf" else ".docx"
    return None


def audit_rows(rows: list[dict], store, tenant_id: str, parsing_map: dict[str, tuple[bytes, str]]) -> dict:
    """生成逐份文档的原件审查结果与汇总。"""
    items = []
    by_mime: dict[str, int] = {}
    with_blob = readable = 0
    for row in rows:
        present = bool(row["blob_name"])
        ok = can_read_blob(store, tenant_id, row["blob_name"])
        by_mime[row["mime_type"]] = by_mime.get(row["mime_type"], 0) + 1
        with_blob += int(present)
        readable += int(ok)
        items.append({
            "id": row["id"],
            "title": row["title"],
            "mime_type": row["mime_type"],
            "blob_name": row["blob_name"],
            "has_blob": present,
            "readable": ok,
            "chunks": int(row["chunks"]),
            "embedded": int(row["embedded"]),
            "need_original": not ok,
            "backfillable": derive_original(row, parsing_map) is not None,
        })
    missing = [item["id"] for item in items if not item["readable"]]
    return {
        "total": len(items),
        "by_mime": by_mime,
        "with_blob": with_blob,
        "readable": readable,
        "missing_or_unreadable": len(missing),
        "missing_ids": missing,
        "items": items,
    }


def backfill_rows(conn, rows: list[dict], store, tenant_id: str, parsing_map: dict[str, tuple[bytes, str]],
                  dry_run: bool) -> dict:
    """为缺失或不可读的原件写入 blob 并更新当前版本记录。"""
    backfilled = []
    unresolved = []
    for row in rows:
        if can_read_blob(store, tenant_id, row["blob_name"]):
            continue
        derived = derive_original(row, parsing_map)
        if derived is None:
            unresolved.append(row["id"])
            continue
        data, mime, suffix = derived
        if dry_run:
            backfilled.append(row["id"])
            continue
        blob_name = job_repo.generate_id("blob") + suffix
        store.put_blob(tenant_id, blob_name, data)
        conn.execute(
            "UPDATE document_versions SET blob_name=%s, mime_type=%s "
            "WHERE tenant_id=%s AND document_id=%s AND version=%s",
            (blob_name, mime, tenant_id, row["id"], row["current_version"]),
        )
        backfilled.append(row["id"])
    return {"backfilled": len(backfilled), "backfilled_ids": backfilled, "unresolved_ids": unresolved}


def main() -> int:
    """命令行入口：审查或回填知识文档原件。"""
    parser = argparse.ArgumentParser(description="知识文档原件审查与回填")
    parser.add_argument("--tenant", default="mofa")
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    args = parser.parse_args()
    if not args.audit and not args.backfill:
        args.audit = True

    store = get_blob_store()
    parsing_map = parsing_originals()
    with database_connection() as conn:
        tenant = resolve_tenant(conn, args.tenant)
        result: dict = {"tenant": tenant["code"]}
        rows = load_rows(conn, tenant["id"])
        result["total"] = len(rows)
        if args.backfill:
            result["backfill"] = backfill_rows(conn, rows, store, tenant["id"], parsing_map, args.dry_run)
            if not args.dry_run:
                rows = load_rows(conn, tenant["id"])
        if args.audit:
            result["audit"] = audit_rows(rows, store, tenant["id"], parsing_map)
            report = Path(args.report)
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            result["report"] = str(report)
    print(json.dumps({key: value for key, value in result.items() if key != "audit"}, ensure_ascii=False))
    if "audit" in result:
        audit = {key: value for key, value in result["audit"].items() if key != "items"}
        print(json.dumps(audit, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())