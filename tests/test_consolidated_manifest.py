"""合并知识文档清单与原件摘要的一致性校验。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONSOLIDATED = ROOT / "data" / "consolidated"


def test_manifest_files_exist_and_hashes_match() -> None:
    """清单中的每份合并原件都存在且 sha256 一致。"""
    payload = json.loads((CONSOLIDATED / "manifest.json").read_text(encoding="utf-8"))
    assert payload["files"]
    for item in payload["files"]:
        path = CONSOLIDATED / Path(item["file"]).name
        assert path.is_file(), item["file"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
        assert item["source_count"] > 0
        assert item["chars"] > 0
        assert item["level"] in (1, 2, 3)


def test_manifest_covers_business_formats() -> None:
    """合并清单同时包含 PDF 与 Word，且标题唯一。"""
    payload = json.loads((CONSOLIDATED / "manifest.json").read_text(encoding="utf-8"))
    formats = {item["format"] for item in payload["files"]}
    assert formats == {"pdf", "docx"}
    titles = [item["title"] for item in payload["files"]]
    assert len(titles) == len(set(titles))