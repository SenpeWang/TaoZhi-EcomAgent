"""批量导入企业语料：仅扫描合并后的长文档，按清单设置权限并建立索引。"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any, Iterable

from taozhi.config import load_config
from taozhi.domain.text_guard import strip_invalid_text
from taozhi.infrastructure.knowledge.embedding import (
    available as embed_available,
    encode_passages,
    embedding_input,
)
from taozhi.infrastructure.knowledge.storage import get_blob_store
from taozhi.infrastructure.persistence import job_repo
from taozhi.infrastructure.persistence.database import database_connection, fetch_all, fetch_one

ROOT = Path(__file__).resolve().parents[1]
CONSOLIDATED_MANIFEST = ROOT / "data" / "documents" / "manifest.json"

MIME_BY_SUFFIX = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
}

DEFAULT_POLICY = {"scope": "company", "level": 2, "ai_allowed": True}
CONSOLIDATED_META: dict[str, dict] = {}


def load_consolidated_meta() -> dict[str, dict]:
    """读取合并清单，按文件名返回标题、权限与格式。"""
    if not CONSOLIDATED_MANIFEST.is_file():
        return {}
    files = json.loads(CONSOLIDATED_MANIFEST.read_text(encoding="utf-8")).get("files", [])
    return {Path(item["file"]).name: item for item in files}


def policy_for(path: Path) -> dict[str, Any]:
    """按合并清单返回文档权限策略。"""
    meta = CONSOLIDATED_META.get(path.name)
    if meta:
        return {"scope": meta.get("scope", "company"), "level": int(meta.get("level", 2)),
                "ai_allowed": bool(meta.get("ai_allowed", True))}
    return dict(DEFAULT_POLICY)


def read_pages(path: Path, data: bytes) -> tuple[str, list[tuple[int, str]]]:
    """读取单个原件的正文文本与分页内容。"""
    from taozhi.infrastructure.knowledge.ingest import (
        extract_docx_text_bytes,
        extract_pdf_pages_bytes,
        parse,
    )

    mime = MIME_BY_SUFFIX[path.suffix.lower()]
    meta = CONSOLIDATED_META.get(path.name) or {}
    if meta.get("text_file"):
        text_path = ROOT / "data" / meta["text_file"]
        body = text_path.read_text(encoding="utf-8")
        return body, [(0, body)]
    if path.parent.name != "consolidated":
        from taozhi.infrastructure.knowledge.ingest import parse
        return parse(data, mime)
    if mime == "application/pdf":
        pages = extract_pdf_pages_bytes(data, enforce_limits=False)
    else:
        pages = [(0, extract_docx_text_bytes(data, table_sep=" | "))]
    body = "\n\n".join(text for _, text in pages)
    if not body.strip() or len(body) > 1_000_000:
        raise ValueError(f"{path.name} 正文为空或超过合并文档上限")
    return body, pages


def title_of(path: Path, data: bytes) -> str:
    """优先使用合并清单标题，缺省时读取原件内嵌标题。"""
    meta = CONSOLIDATED_META.get(path.name)
    if meta and meta.get("title"):
        return str(meta["title"])[:120]
    title = ""
    if path.suffix.lower() == ".pdf":
        import fitz

        with fitz.open(stream=data, filetype="pdf") as document:
            title = (document.metadata or {}).get("title") or ""
    elif path.suffix.lower() == ".docx":
        from docx import Document

        title = Document(io.BytesIO(data)).core_properties.title or ""
    return (title.strip() or path.stem.replace("_", " "))[:120]


def iter_sources(dirs: Iterable[Path]) -> Iterable[Path]:
    """展开待导入原件，跳过清单与说明文件。"""
    for base in dirs:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in MIME_BY_SUFFIX:
                continue
            if path.name.lower() in {"readme.md", "readme.pdf", "manifest.json"}:
                continue
            yield path


def purge_imported(conn, tenant_id: str) -> int:
    """删除旧批量导入文档及其切片、授权、版本记录。"""
    rows = fetch_all(conn, "SELECT id, current_version FROM documents WHERE tenant_id=%s AND doc_kind='business'", (tenant_id,))
    for row in rows:
        conn.execute("DELETE FROM knowledge_mentions WHERE document_id=%s", (row["id"],))
        conn.execute("DELETE FROM chunks WHERE document_id=%s", (row["id"],))
        conn.execute("DELETE FROM document_grants WHERE document_id=%s", (row["id"],))
        conn.execute("DELETE FROM document_versions WHERE document_id=%s", (row["id"],))
        conn.execute("DELETE FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, row["id"]))
    return len(rows)


def import_files(dirs: list[Path], tenant_id: str, dry_run: bool = False, purge: bool = False) -> dict[str, int]:
    """执行批量导入并返回统计。"""
    from taozhi.infrastructure.knowledge import es_index
    from taozhi.infrastructure.knowledge.ingest import split
    from taozhi.infrastructure.persistence.document_repo import index_mentions

    stats = {"scanned": 0, "imported": 0, "skipped": 0, "failed": 0, "chunks": 0, "purged": 0}
    if not dry_run and not embed_available():
        print("嵌入服务不可用，终止导入", file=sys.stderr)
        raise SystemExit(2)
    store = get_blob_store() if not dry_run else None

    with database_connection() as conn:
        tenant_row = fetch_one(conn, "SELECT id FROM tenants WHERE code=%s", (tenant_id,))
        if tenant_row:
            tenant_id = tenant_row["id"]
        root_node = fetch_one(
            conn, "SELECT id FROM org_nodes WHERE tenant_id=%s AND kind='company' AND active ORDER BY id LIMIT 1", (tenant_id,))
        creator = fetch_one(
            conn, "SELECT id FROM users WHERE tenant_id=%s AND active AND system_admin ORDER BY username LIMIT 1", (tenant_id,))
        if not root_node or not creator:
            print("缺少公司根节点或管理员账号，终止", file=sys.stderr)
            raise SystemExit(2)
        node_id, creator_id = root_node["id"], creator["id"]
        if purge and not dry_run:
            stats["purged"] = purge_imported(conn, tenant_id)

        for path in iter_sources(dirs):
            stats["scanned"] += 1
            try:
                data = path.read_bytes()
                body, pages = read_pages(path, data)
                body = strip_invalid_text(body)
                pages = [(page, strip_invalid_text(text)) for page, text in pages]
                if not body.strip():
                    stats["skipped"] += 1
                    continue
                digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
                doc_id = (CONSOLIDATED_META.get(path.name) or {}).get("doc_id") or "IMP_" + digest[:16]
                existing = fetch_one(
                    conn, "SELECT content_hash FROM document_versions WHERE document_id=%s AND version=1", (doc_id,))
                if existing and existing["content_hash"] == digest:
                    stats["skipped"] += 1
                    continue
                policy = policy_for(path)
                title = title_of(path, data)
                if dry_run:
                    stats["imported"] += 1
                    continue
                suffix = path.suffix.lower()
                mime = MIME_BY_SUFFIX[suffix]
                blob_name = job_repo.generate_id("blob") + suffix
                store.put_blob(tenant_id, blob_name, data)
                conn.execute("DELETE FROM knowledge_mentions WHERE document_id=%s", (doc_id,))
                conn.execute("DELETE FROM chunks WHERE document_id=%s", (doc_id,))
                conn.execute("DELETE FROM document_versions WHERE document_id=%s", (doc_id,))
                conn.execute("DELETE FROM documents WHERE tenant_id=%s AND id=%s", (tenant_id, doc_id))
                conn.execute(
                    "INSERT INTO documents(id,tenant_id,node_id,creator_id,title,scope,level,ai_allowed,state,current_version,doc_kind) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'published',1,'business')",
                    (doc_id, tenant_id, node_id, creator_id, title, policy["scope"], policy["level"], policy["ai_allowed"]),
                )
                conn.execute(
                    "INSERT INTO document_versions(tenant_id,document_id,version,title,body,content_hash,"
                    "blob_name,mime_type,created_by) VALUES(%s,%s,1,%s,%s,%s,%s,%s,%s)",
                    (tenant_id, doc_id, title, body, digest, blob_name, mime, creator_id),
                )
                chunks = split(pages or [(0, body)], doc_id, 1)
                for chunk in chunks:
                    chunk["text"] = strip_invalid_text(chunk["text"])
                vectors = []
                for start in range(0, len(chunks), 64):
                    batch = chunks[start:start + 64]
                    vectors.extend(encode_passages([embedding_input(title, ch["text"]) for ch in batch]))
                for chunk, vector in zip(chunks, vectors):
                    conn.execute(
                        "INSERT INTO chunks(id,tenant_id,document_id,version,ordinal,page,text,embedding) "
                        "VALUES(%s,%s,%s,1,%s,%s,%s,%s)",
                        (chunk["id"], tenant_id, doc_id, chunk["ordinal"], chunk["page"], chunk["text"], vector),
                    )
                index_mentions(conn, tenant_id, doc_id, 1, chunks)
                stats["chunks"] += len(chunks)
                stats["imported"] += 1
                if es_index.available():
                    es_index.delete_chunks(doc_id, 1)
                    rows = fetch_all(
                        conn,
                        "SELECT c.id,c.tenant_id,c.document_id,c.version,c.ordinal,c.page,c.text,d.title "
                        "FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.document_id=%s AND c.version=1",
                        (doc_id,),
                    )
                    es_index.index_chunks(rows)
            except Exception as exc:
                stats["failed"] += 1
                print(f"失败 {path.relative_to(ROOT)}: {type(exc).__name__} {exc}"[:200], file=sys.stderr)
    return stats


def main() -> int:
    """命令行入口：解析参数并执行导入。"""
    global CONSOLIDATED_META
    parser = argparse.ArgumentParser(description="批量导入合并后的企业长文档并建立向量索引")
    parser.add_argument("--dirs", nargs="*", default=["data/documents"])
    parser.add_argument("--tenant", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--purge", action="store_true")
    args = parser.parse_args()
    CONSOLIDATED_META = load_consolidated_meta()
    tenant = args.tenant or load_config().tenant_code
    dirs = [ROOT / item for item in args.dirs]
    stats = import_files(dirs, tenant, dry_run=args.dry_run, purge=args.purge)
    print(
        f"扫描 {stats['scanned']} / 导入 {stats['imported']} / 跳过 {stats['skipped']} / "
        f"失败 {stats['failed']} / 切片 {stats['chunks']} / 清理旧文档 {stats['purged']}"
    )
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())