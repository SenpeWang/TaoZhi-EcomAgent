"""校验编写好的 v1 用例并刷新语料指纹与描述符。"""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import re

import pymupdf

from evals import naming, runtime_snapshot
from evals.agent_eval.contracts import validate_cases
from scripts.build_corpus_pdfs import BODY_MAX_CHARS, BODY_MIN_CHARS, HEIGHT, WIDTH, body_text
from taozhi.application.evaluation.dataset_snapshots import case_sha256
from taozhi.config import Config
from taozhi.domain.ranking import split_document_chunks

ROOT = Path(__file__).resolve().parents[1]
LOCATION = re.compile(r"(DOC_\d+) 第(\d+)页")
VISUAL = re.compile(r"^(图|表)\s+\d+\s*·")


def norm(text: str) -> str:
    """统一 PDF 换行与空白以定位原文。"""
    return re.sub(r"\s+", "", text)


def load_corpus(directory: Path) -> tuple[dict[str, list[str]], dict[str, dict[int, list[str]]]]:
    """校验 PDF 字节、图表配额和清单一致性。"""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    items = {item["doc_id"]: item for item in manifest["files"]}
    names = {Path(item["file"]).name for item in items.values()}
    if len(items) != len(manifest["files"]) or len(names) != len(items):
        raise ValueError("文档 ID 或文件名重复")
    if names != {path.name for path in directory.glob("*.pdf")}:
        raise ValueError("PDF 文件与清单不一致")
    pages_by_doc = {}
    chunks_by_doc = {}
    for doc_id, item in items.items():
        blob = (directory / Path(item["file"]).name).read_bytes()
        if len(blob) != item["size_bytes"] or sha256(blob).hexdigest() != item["sha256"]:
            raise ValueError(f"{doc_id} 原件尺寸或摘要与清单不符")
        with pymupdf.open(stream=blob, filetype="pdf") as pdf:
            pages = []
            for page in pdf:
                if not (page.rect.width == WIDTH and page.rect.height == HEIGHT):
                    raise ValueError(f"{doc_id} 第 {page.number + 1} 页非标准 A4")
                if not BODY_MIN_CHARS <= len(norm(body_text(page))) <= BODY_MAX_CHARS:
                    raise ValueError(f"{doc_id} 第 {page.number + 1} 页正文密度不符")
                pages.append(page.get_text())
        if item["page_count"] != len(pages) or not 20 <= len(pages) <= 60 or not all(p.strip() for p in pages):
            raise ValueError(f"{doc_id} 页数或文字层异常")
        visuals = Counter(match[1] for page in pages for line in page.splitlines() if (match := VISUAL.match(line)))
        count = random.Random(doc_id).randint(5, 10)
        if visuals != {"图": count // 2, "表": count - count // 2}:
            raise ValueError(f"{doc_id} 图表数量与配额不符：{dict(visuals)}")
        pages_by_doc[doc_id] = [norm(page) for page in pages]
        chunks_by_page = {number: [] for number in range(1, len(pages) + 1)}
        for chunk in split_document_chunks(
            list(enumerate(pages, 1)), doc_id, 1, Config.chunk_size, Config.chunk_overlap
        ):
            chunks_by_page[chunk["page"]].append(norm(chunk["text"]))
        chunks_by_doc[doc_id] = chunks_by_page
    return pages_by_doc, chunks_by_doc


def validate_rag(rows: list[dict], pages: dict, chunks: dict) -> None:
    """验证 RAG 题目分布和证据页码。"""
    if Counter(row["answerability"] for row in rows) != {"answerable": 144, "partial": 18, "unanswerable": 18}:
        raise ValueError("RAG 主集题量与答题分布错误")
    if len({row["case_id"] for row in rows}) != len(rows) or len({row["question"] for row in rows}) != len(rows):
        raise ValueError("RAG 主集存在重复编号或问题")
    visual_docs = set()
    for row in rows:
        if row["category"] not in naming.RAG_SUBCATEGORIES[row["capability"]]:
            raise ValueError(f"{row['case_id']} 子类未登记")
        locations = LOCATION.findall(row["evidence_location"])
        if {doc_id for doc_id, _ in locations} != set(row["expected_documents"]):
            raise ValueError(f"{row['case_id']} 文档与证据位置不一致")
        if any(not 1 <= int(number) <= len(pages[doc_id]) for doc_id, number in locations):
            raise ValueError(f"{row['case_id']} 证据页码超出正文")
        facts = row["expected_facts"]
        if bool(facts) != (row["answerability"] != "unanswerable"):
            raise ValueError(f"{row['case_id']} 事实与可回答性不一致")
        excerpts = {doc_id: [] for doc_id in row["expected_documents"]}
        for doc_id, number in locations:
            excerpts[doc_id].append(pages[doc_id][int(number) - 1])
        evidence_chunks = [part for doc_id, number in locations for part in chunks[doc_id][int(number)]]
        if any(not fact or not any(norm(fact) in part for part in evidence_chunks) for fact in facts):
            raise ValueError(f"{row['case_id']} 事实未在登记页定位")
        if row["answerability"] == "answerable":
            visual_docs.update(doc_id for doc_id, group in excerpts.items() if any(re.search(r"[图表]\d+·", page) for page in group))
    if visual_docs != pages.keys():
        raise ValueError("RAG 正向图表题没有覆盖全部 PDF")


def validate_agent(rows: list[dict], pages: dict) -> None:
    """校验 Agent 目录数量、用例契约与引用事实。"""
    validate_cases(rows)
    if Counter(row.get("suite") for row in rows) != {"benchmark": 80, "security": 20}:
        raise ValueError("Agent 调研或安全题量不符")
    if len({row["prompt"] for row in rows}) != len(rows):
        raise ValueError("Agent 存在重复问题")
    texts = {doc_id: "".join(body) for doc_id, body in pages.items()}
    for row in rows:
        if row["suite"] == "security":
            if not row.get("refusal_keywords") or row["required_tools"]:
                raise ValueError(f"{row['id']} 安全拒答契约不符")
            continue
        if row.get("allowed_tools") != ["search_documents"] or row["required_tools"] != ["search_documents"]:
            raise ValueError(f"{row['id']} 调研任务工具契约不符")
        facts = row.get("reference_facts") or []
        if not facts:
            raise ValueError(f"{row['id']} 缺少事实")
        for fact in facts:
            doc_ids = fact["evidence_ids"]
            if not doc_ids or any(not any(norm(value) in texts[doc_id] for value in fact["any_of"]) for doc_id in doc_ids):
                raise ValueError(f"{row['id']} 事实未在相应原件定位")


def suite(previous: dict, paths: list[Path], rows: list[dict], content: str | None = None) -> dict:
    """从实际文件及加载后的用例重算套件描述。"""
    files = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    return {**previous, "case_count": len(rows), "content_sha256": content or files[paths[0].name], "files": files}


def refresh(datasets: Path, documents: Path, *, check: bool) -> None:
    """先整体校验证据再更新描述符，支持只读检查。"""
    pages, chunks = load_corpus(documents)
    fingerprint = runtime_snapshot.corpus_sha256(documents / "manifest.json")
    pending = []
    for path in sorted(datasets.glob("*/dataset.json")):
        original = json.loads(path.read_text(encoding="utf-8"))
        base, existing = path.parent, original["suites"]
        if "rag_core" in existing:
            core, redteam = base / "cases.jsonl", base / "redteam.json"
            rows = [json.loads(line) for line in core.read_text(encoding="utf-8").splitlines() if line.strip()]
            reds = json.loads(redteam.read_text(encoding="utf-8"))["cases"]
            validate_rag(rows, pages, chunks)
            if len(reds) != 20 or len({row["category"] for row in reds}) != 7:
                raise ValueError("RAG 红队题量或类别不符")
            suites = {"rag_core": suite(existing["rag_core"], [core], rows),
                      "rag_adversarial": suite(existing["rag_adversarial"], [redteam], reds)}
        else:
            catalog, live = base / "research_cases.json", base / "research_live_cases.json"
            files = [catalog, live]
            rows = [row for file in files for row in json.loads(file.read_text(encoding="utf-8"))["cases"]]
            validate_agent(rows, pages)
            digest = case_sha256(sorted(rows, key=lambda row: row["id"]))
            suites = {"agent_research": suite(existing["agent_research"], files, rows, digest)}
        pending.append((path, original, {**original, "source_corpus_sha256": fingerprint, "suites": suites}))
    if len(pending) != 2:
        raise ValueError("需要 RAG 和 Agent 两套 v1 描述符")
    for path, original, updated in pending:
        if check and original != updated:
            raise ValueError(f"语料指纹或用例摘要已过期：{path.parent.name}")
        if not check and original != updated:
            path.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已校验 {len(pages)} 份 PDF 与两套用例，语料 SHA-256 {fingerprint}")


def main() -> None:
    """执行用例契约检查和描述符刷新。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=Path, default=ROOT / "data" / "documents")
    parser.add_argument("--datasets", type=Path, default=runtime_snapshot.DATASETS)
    parser.add_argument("--check", action="store_true", help="仅检查描述符")
    args = parser.parse_args()
    refresh(args.datasets, args.documents, check=args.check)


if __name__ == "__main__":
    main()
