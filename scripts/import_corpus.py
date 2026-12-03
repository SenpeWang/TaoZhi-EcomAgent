#!/usr/bin/env python3
"""文档清单导入 CLI：只解析参数并调用 application 导入服务。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from taozhi.domain.interfaces.documents import DocumentSpec
from taozhi.interface.container import build_document_import_service


def load_manifest(path: Path) -> list[tuple[DocumentSpec, bytes]]:
    """读取清单与原件字节。"""
    payload = json.loads(path.read_text(encoding="utf-8"))
    result = []
    for item in payload["files"]:
        data = (ROOT / "data" / item["file"]).read_bytes()
        spec = DocumentSpec(
            doc_id=item["doc_id"], code=item["code"], title=item["title"],
            category=item["category"], level=int(item["level"]), scope=item.get("scope", "company"),
            ai_allowed=bool(item.get("ai_allowed", True)), mime_type=item["mime_type"],
            file=item["file"],
        )
        result.append((spec, data))
    return result


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="导入企业文档 PDF")
    parser.add_argument("--manifest", default="data/documents/manifest.json")
    parser.add_argument("--tenant", default="mofa")
    parser.add_argument("--purge", action="store_true")
    args = parser.parse_args()
    documents = load_manifest(ROOT / args.manifest)
    result = build_document_import_service().import_documents(args.tenant, documents, purge=args.purge)
    print(f"导入 {result.imported} / 切片 {result.chunks} / 清理旧文档 {result.purged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())