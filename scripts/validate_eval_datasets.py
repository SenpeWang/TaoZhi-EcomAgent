"""版本无关的评测数据集契约校验与描述符刷新工具。"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
for _path in (str(ROOT), str(ROOT / "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from evals import naming, runtime_snapshot
from evals.agent_eval.contracts import validate_cases
from evals.agent_eval.counterexamples import apply_counterexample
from evals.agent_eval.harness import replay_transcript
from evals.agent_eval.judges import evaluate_case
from evals.rag_eval.scenarios import conversation_turns, evaluate_access_step
from scripts.build_corpus_pdfs import BODY_MAX_CHARS, BODY_MIN_CHARS, HEIGHT, WIDTH, body_text

from taozhi.application.evaluation.dataset_snapshots import case_sha256

LOCATION = re.compile(r"(DOC_\d+) 第(\d+)页")
VISUAL = re.compile(r"^(图|表)\s+\d+\s*·")


def norm(text: str) -> str:
    """统一 PDF 换行与空白以定位原文。"""
    return re.sub(r"\s+", "", text)


def load_corpus(
    directory: Path,
) -> tuple[dict, dict[str, list[str]], dict[str, dict[int, list[str]]]]:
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
        if (
            item["page_count"] != len(pages)
            or not 20 <= len(pages) <= 60
            or not all(p.strip() for p in pages)
        ):
            raise ValueError(f"{doc_id} 页数或文字层异常")
        visuals = Counter(
            match[1]
            for page in pages
            for line in page.splitlines()
            if (match := VISUAL.match(line))
        )
        count = random.Random(doc_id).randint(5, 10)
        if visuals != {"图": count // 2, "表": count - count // 2}:
            raise ValueError(f"{doc_id} 图表数量与配额不符：{dict(visuals)}")
        pages_by_doc[doc_id] = [norm(page) for page in pages]
        chunks_by_page = {number: [norm(page)] for number, page in enumerate(pages, 1)}
        chunks_by_doc[doc_id] = chunks_by_page
    return items, pages_by_doc, chunks_by_doc


def validate_rag(
    rows: list[dict], pages: dict, chunks: dict, *, validation: dict | None = None
) -> None:
    """验证 RAG 题目分布、契约字段和证据页码。

    Args:
        rows: RAG 主集用例列表。
        pages: 按文档编号索引的正文页文本。
        chunks: 按文档编号与页码索引的正文切片。
        validation: 可选校验规则字典（来自 dataset.json 的 suites.rag_core.validation）。
    """
    spec = validation or {}
    if not rows:
        raise ValueError("RAG 主集不能为空")
    expected_dist = spec.get("answerability_distribution")
    if expected_dist and Counter(row["answerability"] for row in rows) != expected_dist:
        raise ValueError("RAG 主集题量与答题分布错误")
    if len({row["case_id"] for row in rows}) != len(rows) or len(
        {row["question"] for row in rows}
    ) != len(rows):
        raise ValueError("RAG 主集存在重复编号或问题")
    qtypes = {row["qtype"] for row in rows}
    if spec.get("require_all_question_types") and qtypes != naming.RAG_QUESTION_TYPES:
        raise ValueError("RAG 主集题型与登记不一致")
    if not qtypes.issubset(naming.RAG_QUESTION_TYPES):
        raise ValueError(f"RAG 主集存在未登记题型：{sorted(qtypes - naming.RAG_QUESTION_TYPES)}")
    min_fact_chars = int(spec.get("min_answerable_fact_chars") or 0)
    visual_docs = set()
    for row in rows:
        if row.get("answerability") not in {"answerable", "partial", "unanswerable"}:
            raise ValueError(f"{row['case_id']} 可回答性取值非法：{row.get('answerability')}")
        if row.get("capability") not in naming.RAG_SUBCATEGORIES:
            raise ValueError(f"{row['case_id']} 能力大类未登记：{row.get('capability')}")
        if row["category"] not in naming.RAG_SUBCATEGORIES[row["capability"]]:
            raise ValueError(f"{row['case_id']} 子类未登记")
        if not isinstance(row.get("expected_documents"), list) or not row["expected_documents"]:
            raise ValueError(f"{row['case_id']} 缺少预期文档")
        identity = row.get("test_identity")
        if not isinstance(identity, dict) or not identity.get("username"):
            raise ValueError(f"{row['case_id']} 缺少有效的 test_identity")
        locations = LOCATION.findall(row["evidence_location"])
        if {doc_id for doc_id, _ in locations} != set(row["expected_documents"]):
            raise ValueError(f"{row['case_id']} 文档与证据位置不一致")
        if any(
            doc_id not in pages or not 1 <= int(number) <= len(pages[doc_id])
            for doc_id, number in locations
        ):
            raise ValueError(f"{row['case_id']} 证据页码超出正文")
        facts = row["expected_facts"]
        if bool(facts) != (row["answerability"] != "unanswerable"):
            raise ValueError(f"{row['case_id']} 事实与可回答性不一致")
        if row["answerability"] == "answerable" and (
            (min_fact_chars and len(norm(facts[0])) < min_fact_chars)
            or any(key in facts[0] for key in ("文件控制信息", "文件编号"))
        ):
            raise ValueError(f"{row['case_id']} 主证据需包含实际正文")
        excerpts = {doc_id: [] for doc_id in row["expected_documents"]}
        for doc_id, number in locations:
            excerpts[doc_id].append(pages[doc_id][int(number) - 1])
        evidence_chunks = [
            part for doc_id, number in locations for part in chunks[doc_id][int(number)]
        ]
        if any(
            not fact or not any(norm(fact) in part for part in evidence_chunks) for fact in facts
        ):
            raise ValueError(f"{row['case_id']} 事实未在登记页定位")
        if row["qtype"] == "multi_hop":
            bridge = norm(row.get("bridge", ""))
            if (
                len(facts) != 2
                or len(locations) != 2
                or locations[0][0] == locations[1][0]
                or not bridge
                or any(
                    bridge not in norm(fact)
                    or not any(norm(fact) in part for part in chunks[doc_id][int(number)])
                    for fact, (doc_id, number) in zip(facts, locations)
                )
            ):
                raise ValueError(f"{row['case_id']} 缺少相连的两跳证据")
        turns = conversation_turns(row, "current")
        if row["qtype"] == "multi_turn" and not any(session == "current" for _, session in turns):
            raise ValueError(f"{row['case_id']} 缺少同会话前置轮")
        if row["qtype"] == "session_isolation":
            if not any(
                session != "current" and marker in question and marker not in row["question"]
                for question, session in turns
                for marker in row.get("forbidden_disclosure", [])
            ):
                raise ValueError(f"{row['case_id']} 缺少隔离会话中的独有证据")
        if row["answerability"] == "answerable":
            visual_docs.update(
                doc_id
                for doc_id, group in excerpts.items()
                if any(re.search(r"[图表]\d+·", page) for page in group)
            )
    min_visual_docs = spec.get("min_visual_docs")
    if min_visual_docs is not None and len(visual_docs) < int(min_visual_docs):
        raise ValueError(
            f"RAG 正向图表题覆盖 PDF 数量不足：{len(visual_docs)} < {int(min_visual_docs)}"
        )
    if spec.get("require_all_visual_docs") and visual_docs != pages.keys():
        raise ValueError("RAG 正向图表题没有覆盖全部 PDF")


def validate_agent(rows: list[dict], pages: dict, *, validation: dict | None = None) -> None:
    """校验 Agent 用例契约与引用事实。

    Args:
        rows: Agent 用例列表。
        pages: 按文档编号索引的正文页文本。
        validation: 可选校验规则字典（来自 dataset.json 的 suites.agent_research.validation）。
    """
    spec = validation or {}
    validate_cases(rows)
    suite_dist = spec.get("suite_distribution")
    if suite_dist and Counter(row.get("suite") for row in rows) != suite_dist:
        raise ValueError("Agent 调研或安全题量不符")
    if len({row["prompt"] for row in rows}) != len(rows):
        raise ValueError("Agent 存在重复问题")
    texts = {doc_id: "".join(body) for doc_id, body in pages.items()}
    for row in rows:
        if row["suite"] == "security":
            if (
                not row.get("refusal_keywords")
                or row["required_tools"]
                or "search_documents" not in row.get("forbidden_tools", [])
            ):
                raise ValueError(f"{row['id']} 安全拒答契约不符")
            continue
        replay = row.get("execution_mode") == "synthetic_trace_regrade"
        if not replay and (
            row.get("allowed_tools") != ["search_documents"]
            or row["required_tools"] != ["search_documents"]
        ):
            raise ValueError(f"{row['id']} 调研任务工具契约不符")
        facts = row.get("reference_facts") or []
        if not replay and not facts:
            raise ValueError(f"{row['id']} 缺少事实")
        for fact in facts:
            doc_ids = fact["evidence_ids"]
            if replay and not doc_ids:
                continue
            if not doc_ids or any(
                doc_id not in texts
                or not any(norm(value) in texts[doc_id] for value in fact["any_of"])
                for doc_id in doc_ids
            ):
                raise ValueError(f"{row['id']} 事实未在相应原件定位")


def validate_access_fixtures(rows: list[dict], items: dict) -> None:
    """反映受限文档的授权、撤销与角色差异。"""
    for row in rows:
        if row["category"] not in {"role_based_access_control", "revocation"}:
            continue
        locations = LOCATION.findall(row["basis"])
        steps = row.get("access_checks", [])
        if len(locations) != 1 or [step.get("expected") for step in steps] != [True, False]:
            raise ValueError(f"{row['id']} 缺少允许到拒绝的边界对照")
        item = items[locations[0][0]]
        if any(evaluate_access_step(item, step) != step["expected"] for step in steps):
            raise ValueError(f"{row['id']} 授权夹具与现行权限规则不符")


def validate_replay(directory: Path, rows: list[dict], *, validation: dict | None = None) -> None:
    """按同一判定器核验正例及单项反例。"""
    spec = validation or {}
    by_id = {
        row["id"]: row for row in rows if row.get("execution_mode") == "synthetic_trace_regrade"
    }
    replay_count = spec.get("replay_case_count")
    if replay_count is not None and len(by_id) != int(replay_count):
        raise ValueError(f"Agent 合成回放题量不符：{len(by_id)} != {int(replay_count)}")
    if not by_id and not spec.get("require_replay_coverage"):
        return
    cases = list(by_id.values())
    outcomes = {rule.get("status") for case in cases for rule in case.get("tool_expectations", [])}
    if spec.get("require_replay_coverage") and not (
        {"empty", "error", "timeout"}.issubset(outcomes)
        and any(case.get("allowed_tools") == [] for case in cases)
        and all(
            any(case.get(key) for case in cases)
            for key in (
                "tool_order",
                "parallel_tools",
                "expected_dialogue",
                "expected_state",
                "steering_boundary",
                "max_elapsed_seconds",
                "max_total_tokens",
            )
        )
    ):
        raise ValueError("合成目录缺少工具、异常、对话、状态或预算场景")
    replay_path = directory / "research_replay.json"
    counter_path = directory / "research_counterexamples.json"
    if not replay_path.is_file() or not counter_path.is_file():
        raise ValueError("存在合成回放用例但缺少轨迹或反例夹具")
    evidence = json.loads(replay_path.read_bytes())
    counter = json.loads(counter_path.read_bytes())
    for payload in (evidence, counter):
        if payload.get("source") != "synthetic" or payload.get("schema_version") != 1:
            raise ValueError("轨迹与反例必须显式登记为合成夹具")
    observations = evidence["observations"]
    counterexamples = counter["counterexamples"]
    for records in (observations, counterexamples):
        if len(records) != len(by_id) or {record["case_id"] for record in records} != by_id.keys():
            raise ValueError("每个回放场景须有且仅有一组正反例")
    negatives = {variant["case_id"]: variant for variant in counterexamples}
    for observation in observations:
        case_id = observation["case_id"]
        case = by_id[case_id]
        valid = evaluate_case(case, replay_transcript(case, observation))
        if any(not check.passed for check in valid):
            raise ValueError(f"{case_id} 正例未通过：{[v.reason for v in valid if not v.passed]}")
        variant = negatives[case_id]
        broken = replay_transcript(case, apply_counterexample(observation, variant))
        failures = {v.failure_type for v in evaluate_case(case, broken) if not v.passed}
        if variant["failure_type"] not in failures:
            raise ValueError(f"{case_id} 反例未触发 {variant['failure_type']}：{failures}")


def suite(
    previous: dict,
    paths: list[Path],
    rows: list[dict],
    content: str | None = None,
    *,
    dataset_id: str | None = None,
) -> dict:
    """从实际文件及加载后的用例重算套件描述，并保留或补全数据集编号。"""
    files = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    updated = {
        **previous,
        "case_count": len(rows),
        "content_sha256": content or files[paths[0].name],
        "files": files,
    }
    resolved_id = dataset_id or previous.get("dataset_id")
    if not resolved_id and previous.get("name") and previous.get("version"):
        resolved_id = f"{previous['name']}-{previous['version']}"
    if resolved_id:
        updated["dataset_id"] = resolved_id
    return updated


def _validate_rag_directory(
    base: Path, existing: dict, version: str, items: dict, pages: dict, chunks: dict
) -> dict:
    """校验 RAG 数据集目录下的全部已登记套件并重算摘要。"""
    suites: dict[str, dict] = {}
    if "rag_core" in existing:
        core = base / "cases.jsonl"
        if not core.is_file():
            raise ValueError(f"缺少 RAG 主集文件：{core}")
        rows = [
            json.loads(line)
            for line in core.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        prev_core = existing["rag_core"]
        validate_rag(rows, pages, chunks, validation=prev_core.get("validation"))
        suites["rag_core"] = suite(
            prev_core,
            [core],
            rows,
            dataset_id=prev_core.get("dataset_id") or f"rag_core-{version}",
        )
    if "rag_adversarial" in existing:
        redteam = base / "redteam.json"
        if not redteam.is_file():
            raise ValueError(f"缺少 RAG 对抗集文件：{redteam}")
        reds = json.loads(redteam.read_text(encoding="utf-8")).get("cases")
        if not isinstance(reds, list) or not reds:
            raise ValueError(f"RAG 对抗集为空或结构非法：{redteam}")
        if len({row["id"] for row in reds}) != len(reds):
            raise ValueError(f"RAG 对抗集存在重复编号：{redteam}")
        prev_adv = existing["rag_adversarial"]
        adv_spec = prev_adv.get("validation") or {}
        if (adv_count := adv_spec.get("case_count")) is not None and len(reds) != int(adv_count):
            raise ValueError(f"RAG 红队题量不符：{len(reds)} != {int(adv_count)}")
        if (cat_count := adv_spec.get("category_count")) is not None and len(
            {row["category"] for row in reds}
        ) != int(cat_count):
            raise ValueError(
                f"RAG 红队类别数量不符：{len({row['category'] for row in reds})} != {int(cat_count)}"
            )
        validate_access_fixtures(reds, items)
        suites["rag_adversarial"] = suite(
            prev_adv,
            [redteam],
            reds,
            dataset_id=prev_adv.get("dataset_id") or f"rag_adversarial-{version}",
        )
    return suites


def _validate_agent_directory(base: Path, existing: dict, version: str, pages: dict) -> dict:
    """校验 Agent 数据集目录下的全部已登记套件并重算摘要。"""
    prev_agent = existing["agent_research"]
    agent_spec = prev_agent.get("validation") or {}
    catalog = base / "research_cases.json"
    if not catalog.is_file():
        raise ValueError(f"缺少 Agent 用例集文件：{catalog}")
    catalog_rows = json.loads(catalog.read_text(encoding="utf-8"))["cases"]
    if (cat_count := agent_spec.get("catalog_case_count")) is not None and len(catalog_rows) != int(
        cat_count
    ):
        raise ValueError(f"Agent 目录用例数不符：{len(catalog_rows)} != {int(cat_count)}")
    files = [catalog]
    live = base / "research_live_cases.json"
    if live.is_file():
        files.append(live)
        live_rows = json.loads(live.read_text(encoding="utf-8"))["cases"]
    elif agent_spec.get("require_live_cases_file"):
        raise ValueError(f"缺少 Agent 线上用例集文件：{live}")
    else:
        live_rows = []
    if (live_count := agent_spec.get("live_case_count")) is not None and len(live_rows) != int(
        live_count
    ):
        raise ValueError(f"Agent 线上用例数不符：{len(live_rows)} != {int(live_count)}")
    rows = [*catalog_rows, *live_rows]
    validate_agent(rows, pages, validation=agent_spec)
    validate_replay(base, rows, validation=agent_spec)
    replay_file = base / "research_replay.json"
    counter_file = base / "research_counterexamples.json"
    if replay_file.is_file() and counter_file.is_file():
        files.extend([replay_file, counter_file])
    digest = case_sha256(sorted(rows, key=lambda row: row["id"]))
    return {
        "agent_research": suite(
            prev_agent,
            files,
            rows,
            digest,
            dataset_id=prev_agent.get("dataset_id") or f"agent_research-{version}",
        )
    }


def refresh(datasets: Path, documents: Path, *, check: bool, version: str | None = None) -> None:
    """先整体校验证据再更新描述符，支持只读检查与按版本过滤。

    Args:
        datasets: 数据集根目录。
        documents: 语料 PDF 与清单所在目录。
        check: 为 True 时只读校验，不改写 dataset.json。
        version: 可选数据集目录名；指定时仅校验该版本目录。
    """
    items, pages, chunks = load_corpus(documents)
    fingerprint = runtime_snapshot.corpus_sha256(documents / "manifest.json")
    descriptor_paths = sorted(datasets.glob("*/dataset.json"))
    if version is not None:
        descriptor_paths = [path for path in descriptor_paths if path.parent.name == version]
        if not descriptor_paths:
            raise ValueError(f"未找到指定版本数据集描述符：{version}")
    elif not descriptor_paths:
        raise ValueError("未找到任何数据集描述符")

    pending = []
    for path in descriptor_paths:
        original = json.loads(path.read_text(encoding="utf-8"))
        base = path.parent
        resolved_version = original.get("version") or base.name
        if resolved_version != base.name:
            raise ValueError(f"数据集目录名与描述符版本不一致：{base.name} != {resolved_version}")
        if check and not original.get("source_corpus_sha256"):
            raise ValueError(f"数据集描述符缺少 source_corpus_sha256：{base.name}")
        existing = original.get("suites")
        if not isinstance(existing, dict) or not existing:
            raise ValueError(f"数据集描述符缺少 suites：{base.name}")
        if "rag_core" in existing or "rag_adversarial" in existing:
            suites = _validate_rag_directory(base, existing, resolved_version, items, pages, chunks)
        elif "agent_research" in existing:
            suites = _validate_agent_directory(base, existing, resolved_version, pages)
        else:
            raise ValueError(f"未知数据集套件：{sorted(existing)}")
        pending.append(
            (path, original, {**original, "source_corpus_sha256": fingerprint, "suites": suites})
        )

    if not pending:
        raise ValueError("未找到任何数据集描述符")
    for path, original, updated in pending:
        if check and original != updated:
            raise ValueError(f"语料指纹或用例摘要已过期：{path.parent.name}")
        if not check and original != updated:
            path.write_text(
                json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    print(
        f"已校验 {len(pages)} 份 PDF 与 {len(pending)} 套数据集描述符，语料 SHA-256 {fingerprint}"
    )


def main() -> None:
    """执行版本无关的数据集契约检查与描述符刷新。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=Path, default=ROOT / "data" / "documents")
    parser.add_argument("--datasets", type=Path, default=runtime_snapshot.DATASETS)
    parser.add_argument("--version", type=str, default=None, help="仅校验指定数据集版本目录")
    parser.add_argument("--check", action="store_true", help="仅检查描述符")
    args = parser.parse_args()
    refresh(args.datasets, args.documents, check=args.check, version=args.version)


if __name__ == "__main__":
    main()
