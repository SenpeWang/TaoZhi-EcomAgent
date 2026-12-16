"""防止旧版知识问答节点名与阶段名回潮。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_TARGETS = (ROOT / "src" / "taozhi", ROOT / "web" / "src", ROOT / "docs")
_PRIVATE_DOCS = ROOT / "docs" / "private"
_SUFFIXES = {".py", ".ts", ".vue", ".md", ".css"}
_LEGACY = (
    "analyze" + "_question",
    "retrieve" + "_documents",
    "refine" + "_query",
    "prepare" + "_context",
    "extract" + "_claims",
    "verify" + "_claims",
    "compose" + "_answer",
    "question" + "_analyzed",
    "documents" + "_retrieved",
    "query" + "_refined",
    "context" + "_prepared",
    "claims" + "_verified",
    "answer" + "_composed",
)


def test_legacy_rag_names_are_removed():
    """源码、前端与公开文档中不得再出现旧节点名或旧阶段名。"""
    hits = []
    for base in _TARGETS:
        for path in base.rglob("*"):
            if path.is_relative_to(_PRIVATE_DOCS):
                continue
            if path.suffix not in _SUFFIXES or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for name in _LEGACY:
                if name in text:
                    hits.append(f"{path.relative_to(ROOT)}: {name}")
    assert not hits, "旧知识问答节点名仍存在：" + chr(10).join(hits)
