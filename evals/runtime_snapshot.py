"""评测运行环境快照：数据集版本描述符、Git 提交、Prompt 源文件摘要与算法版本摘要。

只读实现，供两套评测运行器与评测中心入库层共用，保证"数据集版本 + 算法版本"口径唯一：
- 数据集版本从 `evals/datasets/<version>/dataset.json` 读取，内容 sha 以文件实际摘要校验；
- 算法版本由 Git 提交、Prompt 源文件摘要、判定器摘要与模型标识共同决定。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASETS = ROOT / "evals" / "datasets"
DOCUMENT_MANIFEST = ROOT / "data" / "documents" / "manifest.json"
PROMPT_MODULES = (
    "src/taozhi/application/research/prompts.py",
    "src/taozhi/application/rag/prompts.py",
    "src/taozhi/application/orchestration/prompts.py",
    "evals/prompts.py",
    "evals/agent_eval/judges.py",
)
MODEL_ENV_KEYS = (
    "MODEL",
    "SENSENOVA_OVERSEAS_MODEL",
    "DOTS_MODEL",
    "BAILIAN_MODEL",
)


SUITE_EVAL_KIND: dict[str, str] = {
    "rag_core": "rag",
    "rag_adversarial": "rag",
    "agent_research": "agent",
}
_VERSION_DATE = re.compile(r"_(\d{8})(?:_\d+)?$")
_VERSION_NUMBER = re.compile(r"v(\d+)(?:[._](\d+))?")


def suite_eval_kind(suite: str) -> str:
    """返回套件所属评测体系（rag / agent）。"""
    kind = SUITE_EVAL_KIND.get(suite)
    if kind is None:
        raise ValueError(f"未知数据集套件：{suite}")
    return kind


def version_sort_key(version: str) -> tuple[int, int, int, str]:
    """返回版本排序键：日期优先，其次主版本与次版本（minor）。

    Args:
        version: 版本目录名，如 rag_v1_20261203。

    Returns:
        可比较的排序键；非标准版本回退到字符串排序。
    """
    date_match = _VERSION_DATE.search(version)
    date = int(date_match.group(1)) if date_match else 0
    number_match = _VERSION_NUMBER.search(version)
    major = int(number_match.group(1)) if number_match else 0
    minor = int(number_match.group(2) or 0) if number_match else 0
    return date, major, minor, version


def dataset_versions(eval_kind: str | None = None) -> list[str]:
    """列出带描述符的数据集版本；可按 rag/agent 体系过滤。"""
    names = [path.parent.name for path in DATASETS.glob("*/dataset.json") if path.is_file()]
    if eval_kind is None:
        names = [name for name in names if name.startswith(("rag_", "agent_"))]
    else:
        names = [name for name in names if name.startswith(f"{eval_kind}_")]
    return sorted(names, key=version_sort_key)


def corpus_sha256(manifest_path: Path | None = None) -> str:
    """返回当前 PDF 清单的稳定指纹，用于绑定数据集与当前语料。

    指纹只取 ``(doc_id, sha256, page_count)`` 并按 ``doc_id`` 排序，
    因此清单中的生成时间、展示字段变化不会误判语料变化。

    Args:
        manifest_path: 待核验的清单，省略时使用当前语料。

    Returns:
        当前 ``data/documents/manifest.json`` 的十六进制 sha256。

    Raises:
        RuntimeError: 清单缺失或结构非法。
    """
    path = manifest_path or DOCUMENT_MANIFEST
    if not path.is_file():
        raise RuntimeError(f"文档清单不存在：{path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise RuntimeError(f"文档清单结构非法：{path}")
    entries = []
    for item in files:
        if not isinstance(item, dict) or not item.get("doc_id") or not item.get("sha256"):
            raise RuntimeError(f"文档清单条目缺少 doc_id/sha256：{path}")
        entries.append((str(item["doc_id"]), str(item["sha256"]), int(item.get("page_count") or 0)))
    raw = json.dumps(sorted(entries), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def current_dataset_version(eval_kind: str = "rag") -> str:
    """返回与当前 PDF 清单匹配的数据集版本；多个匹配时默认取 v1。

    Raises:
        RuntimeError: 没有任何数据集绑定当前 PDF 清单。
    """
    versions = dataset_versions(eval_kind)
    if not versions:
        raise RuntimeError(f"仓库内没有可用的 {eval_kind} 数据集版本描述符 dataset.json")
    expected = corpus_sha256()
    matches = [v for v in versions if load_descriptor(v).get("source_corpus_sha256") == expected]
    if not matches:
        raise RuntimeError(
            f"没有与当前 PDF 清单匹配的 {eval_kind} 数据集；"
            f"请基于 data/documents 重新生成第一版（当前指纹 {expected[:12]}）"
        )
    return sorted(matches, key=version_sort_key)[0]


def current_version_for_suite(suite: str) -> str:
    """返回套件所属体系的最新版本。"""
    return current_dataset_version(suite_eval_kind(suite))


def load_descriptor(version: str | None = None) -> dict:
    """读取数据集版本描述符；缺失或结构非法时给出明确错误。"""
    resolved = version or current_dataset_version("rag")
    path = DATASETS / resolved / "dataset.json"
    if not path.is_file():
        raise RuntimeError(f"数据集版本描述符不存在：{path}")
    descriptor = json.loads(path.read_text(encoding="utf-8"))
    if descriptor.get("version") != resolved or not isinstance(descriptor.get("suites"), dict):
        raise RuntimeError(f"数据集版本描述符结构非法：{path}")
    if not descriptor.get("source_corpus_sha256"):
        raise RuntimeError(f"数据集版本描述符缺少 source_corpus_sha256：{path}")
    return descriptor


def _sha256_file(path: Path) -> str:
    """计算文件字节摘要。

    Args:
        path: 文件路径。

    Returns:
        十六进制 sha256。
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    """读取 JSONL 文件为对象列表。

    Args:
        path: JSONL 文件路径。

    Returns:
        解析后的字典列表。
    """
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def verify_corpus(version: str) -> None:
    """校验数据集绑定的 PDF 清单指纹与当前语料一致。

    Raises:
        RuntimeError: 数据集不是当前 PDF 生成。
    """
    descriptor = load_descriptor(version)
    expected = corpus_sha256()
    actual = descriptor.get("source_corpus_sha256")
    if actual != expected:
        raise RuntimeError(
            f"数据集 {version} 绑定的 PDF 指纹 {str(actual)[:12]} 与当前语料 {expected[:12]} 不一致，"
            "请重新生成第一版"
        )


def verify_suite_files(version: str, suite: str) -> None:
    """逐文件校验数据集内容摘要，内容变化必须升版本号后才能继续使用。"""
    descriptor = load_descriptor(version)
    definition = descriptor["suites"][suite]
    base = DATASETS / version
    mismatched = []
    for relative, expected in (definition.get("files") or {}).items():
        path = base / relative
        if not path.is_file():
            mismatched.append(f"{relative} 缺失")
            continue
        actual = _sha256_file(path)
        if actual != expected:
            mismatched.append(f"{relative} sha256 期望 {expected[:12]} 实际 {actual[:12]}")
    if mismatched:
        raise RuntimeError(
            f"数据集 {suite}（{version}）内容与登记不一致，请升级版本号：" + "；".join(mismatched)
        )


def dataset_meta(suite: str, version: str | None = None) -> dict:
    """返回数据集版本元数据，供报告内嵌与入库校验。"""
    resolved = version or current_version_for_suite(suite)
    descriptor = load_descriptor(resolved)
    definition = descriptor["suites"][suite]
    return {
        "dataset_id": definition.get("dataset_id") or f"{suite}-{resolved}",
        "version": resolved,
        "suite": suite,
        "eval_kind": definition.get("eval_kind"),
        "case_count": definition.get("case_count"),
        "source_corpus_sha256": descriptor.get("source_corpus_sha256") or "",
        "content_sha256": definition.get("content_sha256"),
        "files": definition.get("files") or {},
        "modes": definition.get("modes") or [],
        "scopes": definition.get("scopes") or [],
    }


def git_sha() -> str:
    """读取当前 Git 提交；无 Git 或读取失败时回退到构建注入的 ECOM_GIT_SHA。"""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        )
    except OSError:
        result = None
    if result is not None and result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return os.environ.get("ECOM_GIT_SHA") or "unknown"


def prompt_module_shas() -> dict[str, str]:
    """计算承载 Prompt 的源文件摘要；缺失文件跳过，不伪造。"""
    shas = {}
    for relative in PROMPT_MODULES:
        path = ROOT / relative
        if path.is_file():
            shas[relative] = _sha256_file(path)
    return shas


def model_labels() -> dict[str, str]:
    """记录模型标识（不含任何密钥或地址中的凭据）。"""
    return {
        key: value
        for key, value in ((key, os.environ.get(key, "")) for key in MODEL_ENV_KEYS)
        if value
    }


def llm_endpoints(settings: object) -> list[tuple[str, str, str, str]]:
    """按运行期 Provider 目录优先级提取已配置的模型通道。

    Args:
        settings: 运行配置对象。

    Returns:
        按故障转移顺序排列的 ``(endpoint_id, base_url, api_key, model_id)`` 列表。
    """
    from taozhi.infrastructure.ai.catalog import build_default_fallback

    fallback = build_default_fallback(settings)
    endpoints: list[tuple[str, str, str, str]] = []
    for provider, model in fallback._entries:
        cfg = provider._config
        endpoints.append(
            (
                str(provider.id),
                str(model.base_url or cfg.base_url).strip().rstrip("/"),
                str(cfg.api_key).strip(),
                str(model.id).strip(),
            )
        )
    return endpoints


def prompt_catalog_versions() -> dict[str, dict[str, str]]:
    """返回运行期与评测期 Prompt 目录的版本与摘要。"""
    from evals.prompts import EVAL_PROMPT_VERSION, EVAL_PROMPTS

    from taozhi.application.orchestration.prompts import (
        ORCHESTRATION_PROMPT_VERSION,
        ORCHESTRATION_PROMPTS,
    )
    from taozhi.application.rag.prompts import RAG_PROMPT_VERSION, RAG_PROMPTS
    from taozhi.application.research.prompts import RESEARCH_PROMPT_VERSION, RESEARCH_PROMPTS

    return {
        "research": {
            "version": RESEARCH_PROMPT_VERSION,
            "checksum": RESEARCH_PROMPTS.catalog_checksum(),
        },
        "rag": {"version": RAG_PROMPT_VERSION, "checksum": RAG_PROMPTS.catalog_checksum()},
        "orchestration": {
            "version": ORCHESTRATION_PROMPT_VERSION,
            "checksum": ORCHESTRATION_PROMPTS.catalog_checksum(),
        },
        "eval": {"version": EVAL_PROMPT_VERSION, "checksum": EVAL_PROMPTS.catalog_checksum()},
    }


def algorithm_snapshot(
    *, judges_sha: str | None = None, model_config_sha: str | None = None
) -> dict:
    """组装算法版本快照：代码、模型、Prompt 与判定器摘要。"""
    return {
        "git_sha": git_sha(),
        "models": model_labels(),
        "prompt_module_sha256": prompt_module_shas(),
        "prompt_catalogs": prompt_catalog_versions(),
        "judges_sha256": judges_sha,
        "model_config_sha256": model_config_sha,
    }


def write_progress(path: str | Path | None, *, stage: str, progress: int, detail: str = "") -> None:
    """把单行进度追加到 JSONL；写失败不影响评测本身。"""
    if not path:
        return
    try:
        line = (
            json.dumps(
                {"stage": stage, "progress": max(0, min(100, int(progress))), "detail": detail},
                ensure_ascii=False,
            )
            + "\n"
        )
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
    except Exception:
        pass
