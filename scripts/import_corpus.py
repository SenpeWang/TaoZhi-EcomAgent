"""文档清单导入 CLI：只解析参数并调用 application 导入服务。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from taozhi.domain.interfaces.documents import DocumentSpec
from taozhi.infrastructure.persistence.database import database_connection, fetch_all
from taozhi.interface.container import bootstrap_runtime, build_document_import_service


def load_manifest(path: Path) -> list[tuple[DocumentSpec, bytes]]:
    """读取清单与原件字节。"""
    payload = json.loads(path.read_text(encoding="utf-8"))
    result = []
    for item in payload["files"]:
        data = (ROOT / "data" / item["file"]).read_bytes()
        spec = DocumentSpec(
            doc_id=item["doc_id"],
            code=item["code"],
            title=item["title"],
            category=item["category"],
            level=int(item["level"]),
            scope=item.get("scope", "company"),
            ai_allowed=bool(item.get("ai_allowed", True)),
            mime_type=item["mime_type"],
            file=item["file"],
        )
        result.append((spec, data))
    return result


def _existing_doc_ids(tenant_code: str) -> set[str]:
    """查询目标租户当前已入库的文档编号集合，供续传导入跳过。

    Args:
        tenant_code: 租户编码。

    Returns:
        已存在的文档编号集合。
    """
    bootstrap_runtime()
    with database_connection() as conn:
        rows = fetch_all(
            conn,
            "SELECT d.id FROM documents d JOIN tenants t ON t.id = d.tenant_id WHERE t.code = %s",
            (tenant_code,),
        )
    return {row["id"] for row in rows}


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="导入企业文档 PDF")
    parser.add_argument("--manifest", default="data/documents/manifest.json")
    parser.add_argument("--tenant", default="mofa")
    parser.add_argument("--purge", action="store_true")
    parser.add_argument(
        "--resume", action="store_true", help="跳过目标租户已存在的文档编号，续传导入剩余文档"
    )
    args = parser.parse_args()
    if args.purge and args.resume:
        parser.error("--purge 与 --resume 互斥")
    documents = load_manifest(ROOT / args.manifest)
    if args.resume:
        existing = _existing_doc_ids(args.tenant)
        documents = [(spec, data) for spec, data in documents if spec.doc_id not in existing]
    result = build_document_import_service().import_documents(
        args.tenant, documents, purge=args.purge
    )
    print(f"导入 {result.imported} / 切片 {result.chunks} / 清理旧文档 {result.purged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
