"""RAG 可插拔默认领域策略实现：上下文轮转压缩、确定性事实核验与高编号引用前置重排。"""

from __future__ import annotations

import re
from typing import Any

from taozhi.domain.context_budget import estimate_tokens
from taozhi.domain.interfaces.rag import PackedEvidence
from taozhi.domain.privacy import redact
from taozhi.domain.rag_verification import verify_grounded_answer

_CITE_MARKER_RE = re.compile(r"\[(\d+)\]")


class RoundRobinEvidenceCompressor:
    """按文档多样性轮转挑选证据并在 Token 预算内格式化为 [1]..[N] 编号块。"""

    def pack(
        self,
        evidence: list[dict[str, Any]],
        *,
        quote_cap: int,
        budget_tokens: int,
        profile: Any,
    ) -> PackedEvidence:
        """执行多文档轮转压缩打包，防止单一长文档垄断上下文窗口。"""
        if not evidence:
            return PackedEvidence(text="", count=0, tokens=0)
        formatted: list[tuple[int, str, int, str]] = []
        grouped: dict[str, list[int]] = {}
        for idx, item in enumerate(evidence):
            title = redact(str(item.get("title") or "授权文档"))
            quote = redact(str(item.get("quote") or "")[:quote_cap])
            version = item.get("version") or 1
            page = item.get("page")
            page_label = f" · 第{page}页" if page else ""
            block = f"[{idx + 1}] 《{title}》（V{version}{page_label}）\n{quote}"
            block_tokens = estimate_tokens(block, profile=profile)
            doc_key = str(item.get("document_id") or f"__doc_{idx}")
            formatted.append((idx, doc_key, block_tokens, block))
            grouped.setdefault(doc_key, []).append(idx)

        rr_indices: list[int] = []
        max_depth = max(len(indices) for indices in grouped.values())
        for depth in range(max_depth):
            for indices in grouped.values():
                if depth < len(indices):
                    rr_indices.append(indices[depth])

        selected: list[int] = []
        used_tokens = 0
        for idx in rr_indices:
            block_tokens = formatted[idx][2]
            if selected and used_tokens + block_tokens > budget_tokens:
                continue
            selected.append(idx)
            used_tokens += block_tokens

        ordered_blocks = [formatted[idx][3] for idx in sorted(selected)]
        return PackedEvidence(
            text="\n\n".join(ordered_blocks),
            count=len(ordered_blocks),
            tokens=used_tokens,
        )


class DeterministicAnswerVerifier:
    """基于领域规则执行引文越界、数值算式与多文档冲突确定性核验。"""

    def verify(
        self,
        question: str,
        answer: str,
        evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """调用确定性核验规则返回结构化核验报告。"""
        return verify_grounded_answer(question, answer, evidence)


class TopSlotCitationCompactor:
    """当引用落入 top_slots 之外时前置引用并重映射正文 [1]..[N] 编号。"""

    def compact(
        self,
        answer: str,
        evidence: list[dict[str, Any]],
        cited_indices: list[int],
        *,
        top_slots: int = 5,
    ) -> tuple[str, list[dict[str, Any]], list[int], bool]:
        """仅在出现高编号稀疏引用时重排证据并同步改写正文引用标号。"""
        ordered_cited = [i for i in dict.fromkeys(cited_indices) if 0 <= i < len(evidence)]
        if not ordered_cited or max(ordered_cited) < top_slots:
            return answer, evidence, ordered_cited, False
        cited_set = set(ordered_cited)
        uncited = [i for i in range(len(evidence)) if i not in cited_set]
        new_order = ordered_cited + uncited
        if new_order == list(range(len(evidence))):
            return answer, evidence, ordered_cited, False
        index_map = {old_idx: new_idx for new_idx, old_idx in enumerate(new_order)}
        remapped = _CITE_MARKER_RE.sub(
            lambda m: (
                f"[{index_map[int(m.group(1)) - 1] + 1}]"
                if (int(m.group(1)) - 1) in index_map
                else m.group(0)
            ),
            answer,
        )
        return remapped, [evidence[i] for i in new_order], list(range(len(ordered_cited))), True


DEFAULT_EVIDENCE_COMPRESSOR = RoundRobinEvidenceCompressor()
DEFAULT_ANSWER_VERIFIER = DeterministicAnswerVerifier()
DEFAULT_CITATION_COMPACTOR = TopSlotCitationCompactor()
