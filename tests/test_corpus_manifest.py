"""验证演示语料与 incoming 原件清单的 schema、摘要与命名规范。"""

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CORPUS_MANIFEST = DATA / "corpus" / "manifest.json"
CORPUS_SCHEMA = DATA / "corpus" / "manifest.schema.json"
INCOMING_MANIFEST = DATA / "incoming" / "mofa" / "manifest.jsonl"
INCOMING_SCHEMA = DATA / "incoming" / "mofa" / "manifest.schema.json"

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\.(?:pdf|docx|csv)$")
LEGACY_SUFFIXES = {".md", ".txt"}
DOCUMENT_FIELDS = {
    "file",
    "title",
    "publisher",
    "kind",
    "categories",
    "mime_type",
    "size_bytes",
    "sha256",
    "pages",
    "languages",
    "source_page_url",
    "source_pages",
    "redistribution",
    "classification",
}


def load_json(path: Path):
    """读取 JSON 文件。

    Args:
        path: JSON 文件路径。

    Returns:
        解析后的 JSON 对象。
    """
    return json.loads(path.read_text(encoding="utf-8"))


def load_incoming() -> list[dict]:
    """读取 incoming 批次清单。

    Returns:
        JSONL 逐行解析后的记录列表。
    """
    return [
        json.loads(line)
        for line in INCOMING_MANIFEST.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def validator_for(path: Path):
    """按 schema 文件构造校验器。

    Args:
        path: JSON Schema 文件路径。

    Returns:
        带格式检查的 Draft 2020-12 校验器。
    """
    schema = load_json(path)
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def document_entries() -> list[dict]:
    """合并两份清单中的原件记录。

    Returns:
        演示语料与 incoming 记录组成的列表。
    """
    return load_json(CORPUS_MANIFEST)["files"] + load_incoming()


def test_corpus_manifest_matches_schema():
    """验证演示语料清单结构与字段值符合 v2 schema。"""
    manifest = load_json(CORPUS_MANIFEST)
    assert manifest["schema_version"] == 2
    assert datetime.fromisoformat(manifest["generated_at"]).tzinfo is not None
    validator_for(CORPUS_SCHEMA).validate(manifest)
    assert [item["file"] for item in manifest["files"]] == sorted(item["file"] for item in manifest["files"])


def test_incoming_manifest_matches_schema():
    """验证 incoming 批次清单每条记录符合共享原件字段 schema。"""
    validator = validator_for(INCOMING_SCHEMA)
    records = load_incoming()
    assert records
    for record in records:
        validator.validate(record)
        assert set(record["delivery"]) >= {"batch_category", "pending"}


def test_manifests_share_the_same_document_field_names():
    """验证两份清单的原件字段使用同一套命名，不出现同义异名。"""
    corpus_schema = load_json(CORPUS_SCHEMA)["$defs"]["document"]
    incoming_schema = load_json(INCOMING_SCHEMA)
    assert set(corpus_schema["required"]) == DOCUMENT_FIELDS
    assert set(incoming_schema["required"]) == DOCUMENT_FIELDS | {"delivery"}
    assert set(incoming_schema["properties"]) >= DOCUMENT_FIELDS | {"delivery", "model", "region"}


def test_manifest_files_resolve_to_matching_original_bytes():
    """验证清单登记的路径、大小与 SHA-256 与磁盘原件逐条一致。"""
    for entry in document_entries():
        path = DATA / entry["file"]
        assert path.is_file(), entry["file"]
        content = path.read_bytes()
        assert len(content) == entry["size_bytes"], entry["file"]
        assert hashlib.sha256(content).hexdigest() == entry["sha256"], entry["file"]
        if path.suffix == ".pdf":
            assert content.startswith(b"%PDF-"), entry["file"]
        elif path.suffix == ".docx":
            assert content.startswith(b"PK"), entry["file"]


def test_original_filenames_follow_production_slug():
    """验证原件文件名统一为 ASCII kebab-case 并以语言或类型后缀结尾。"""
    for entry in document_entries():
        name = Path(entry["file"]).name
        assert name.isascii(), entry["file"]
        assert " " not in name and "_" not in name, entry["file"]
        assert SLUG_PATTERN.fullmatch(name), entry["file"]


def test_manifests_cover_every_original_under_data():
    """验证两份清单完整覆盖 data 下待入库的 PDF/Word/CSV 原件。"""
    corpus_files = {
        path.relative_to(DATA).as_posix()
        for path in (DATA / "corpus").rglob("*")
        if path.is_file() and path.suffix in {".pdf", ".docx"}
    }
    incoming_files = {
        path.relative_to(DATA).as_posix()
        for path in (DATA / "incoming" / "mofa").rglob("*")
        if path.is_file() and path.suffix in {".pdf", ".docx", ".csv"}
    }
    manifest_files = {entry["file"] for entry in document_entries()}
    assert manifest_files == corpus_files | incoming_files


def test_original_directories_hold_no_legacy_text_sources():
    """验证原件目录不再保留 Markdown 或纯文本语料。"""
    leftovers = [
        path.relative_to(ROOT).as_posix()
        for base in (DATA / "corpus", DATA / "incoming" / "mofa")
        for path in base.rglob("*")
        if path.is_file() and path.suffix.lower() in LEGACY_SUFFIXES
    ]
    assert leftovers == []


def test_manifest_file_paths_are_unique():
    """验证两份清单的文件路径唯一，避免同一原件重复登记。"""
    files = [entry["file"] for entry in document_entries()]
    assert len(files) == len(set(files))