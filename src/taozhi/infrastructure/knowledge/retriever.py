"""授权候选内的不可变检索：BM25 + 本地字符向量 + 语义向量 + HyDE，禁止先全局检索再隐藏。

三路/四路信号各自排序后用倒数排名融合（RRF，k=60），任何一路失效只收窄召回面：
- BM25 路由 Elasticsearch 承担（中文 ik 分词，标题+正文检索，权限过滤前置）；
- ANN 语义路由 PostgreSQL pgvector 承担（chunks.embedding vector(512) + HNSW 近似近邻索引，权限过滤前置）；
- HyDE 向量同样直接参与第一阶段 `_pg_ann` 召回并进入 RRF 融合；
- ES 不可达：BM25 回落本地计算；PG 不可达：语义回落本地全量计算。自动降级不阻断问答。
- ANN 距离闸门：top-k 中无任何切片余弦距离 <= ann_max_distance 即判资料不足；无查询向量时闸门不生效。
- Rerank 精排：带文档标题送入本地交叉编码器 bge-reranker-v2-m3 重排，并结合版本/多实体策略微调排序。
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date, datetime
from typing import Any

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from taozhi.config import Config, load_config
from taozhi.domain.entity_extraction import extract_entities, extract_exact_identifiers
from taozhi.domain.observability import record_retrieval
from taozhi.domain.privacy import redact
from taozhi.domain.question_context import extract_explicit_titles
from taozhi.domain.ranking import (
    RRF_K,
    apply_entity_diversity,
    apply_recency_tiebreak,
    chunk_title,
    dedup_chunks_by_text,
    tokenize_zh,
)
from taozhi.infrastructure.knowledge.embedding import to_vector
from taozhi.infrastructure.knowledge.index_cache import encode_index
from taozhi.infrastructure.observability.tracing import node_span, record_diagnostic
from taozhi.infrastructure.persistence.database import fetch_all
from taozhi.infrastructure.persistence.document_repo import readable_published_documents

RRF_FLOOR = 0.0022
BACKFILL_LIMIT = 256
SEMANTIC_DIM = 512
GATE_MARGIN = 0.06
_EXACT_PHRASE_RERANK_BOOST = 0.025
_EXACT_CODE_RERANK_BOOST = 0.15
_EXACT_UNIQUE_CODE_RERANK_BOOST = 1.0
_EXACT_FIGURE_RERANK_BOOST = 0.08
_SINGLE_EXPLICIT_DOC_MAX_CHUNKS = 8
_MULTI_EXPLICIT_DOC_MAX_CHUNKS = 5


def _explicit_doc_cap(base_cap: int, explicit_count: int) -> int:
    """按显式点名文档数分档计算单文档切片保留上限。"""
    if explicit_count == 1:
        return max(base_cap, _SINGLE_EXPLICIT_DOC_MAX_CHUNKS)
    if explicit_count >= 2:
        return max(base_cap, _MULTI_EXPLICIT_DOC_MAX_CHUNKS)
    return base_cap


def _match_exact_identifiers(codes: list[str], figures: list[str], text: str) -> tuple[bool, bool]:
    """检查候选切片正文是否精确命中目标业务编码或图表编号。

    Args:
        codes: 业务编码列表。
        figures: 图表编号列表（如 ``图01``、``表01``）。
        text: 候选切片正文。

    Returns:
        ``(code_hit, figure_hit)`` 布尔二元组。
    """
    if not text:
        return False, False
    code_hit = bool(codes) and any(
        re.search(rf"(?<![A-Za-z0-9-]){re.escape(code)}(?![A-Za-z0-9-])", text, re.I)
        for code in codes
    )
    figure_hit = False
    if figures:
        for fig in figures:
            kind = fig[0]
            num_digits = str(int(re.sub(r"\D+", "", fig)))
            if re.search(rf"{re.escape(kind)}\s*0*{num_digits}(?![0-9])", text):
                figure_hit = True
                break
    return code_hit, figure_hit


def _query_identifier_chunk_ids(
    conn,
    tenant_id: str,
    target_doc_ids: list,
    patterns: list[str],
    codes: list[str],
    figures: list[str],
    quota: int,
    seen: set[str],
) -> list[str]:
    """在指定文档子集内按精确编码或图表通配模式补查候选切片标识。"""
    if not target_doc_ids or not patterns or quota <= 0:
        return []
    dedup_patterns = list(dict.fromkeys(patterns))
    rows = fetch_all(
        conn,
        "SELECT c.id, c.text FROM chunks c "
        "JOIN documents d ON d.id=c.document_id AND COALESCE(d.published_version, d.current_version)=c.version "
        "WHERE c.tenant_id=%s AND c.document_id=ANY(%s) AND c.text ILIKE ANY(%s) "
        "ORDER BY c.document_id, c.ordinal LIMIT %s",
        (tenant_id, target_doc_ids, dedup_patterns, max(quota * 4, 20)),
    )
    out: list[str] = []
    for row in rows:
        cid = str(row.get("id") or "")
        if not cid or cid in seen:
            continue
        code_hit, fig_hit = _match_exact_identifiers(codes, figures, str(row.get("text") or ""))
        if code_hit or fig_hit:
            seen.add(cid)
            out.append(cid)
            if len(out) >= quota:
                break
    return out


def _exact_identifier_chunk_ids(
    conn,
    tenant_id: str,
    allowed_ids: list,
    codes: list[str],
    figures: list[str],
    quota: int = 4,
    *,
    figure_allowed_ids: list[str] | None = None,
) -> list[str]:
    """在授权文档范围内基于精确业务编码（全局）与图表编号（点名文档内限定）补查候选切片。

    Args:
        conn: 数据库连接；为 None 时跳过。
        tenant_id: 租户标识。
        allowed_ids: 通过权限与时效前置过滤的文档标识列表。
        codes: 业务编码列表。
        figures: 图表编号列表。
        quota: 返回候选上限。
        figure_allowed_ids: 显式点名文档标识列表；非空时图表补查仅限定于此范围。

    Returns:
        命中的 ``chunk_id`` 列表（保持顺序并去重）。
    """
    if conn is None or not allowed_ids or (not codes and not figures) or quota <= 0:
        return []
    seen: set[str] = set()
    out: list[str] = []
    if codes:
        out.extend(
            _query_identifier_chunk_ids(
                conn,
                tenant_id,
                allowed_ids,
                [f"%{code}%" for code in codes],
                codes,
                [],
                quota,
                seen,
            )
        )
    if figures and len(out) < quota:
        fig_patterns: list[str] = []
        for fig in figures:
            kind = fig[0]
            raw_num = re.sub(r"\D+", "", fig)
            num_int = str(int(raw_num))
            fig_patterns.append(f"%{kind}{raw_num}%")
            fig_patterns.append(f"%{kind} {raw_num}%")
            if raw_num != num_int:
                fig_patterns.append(f"%{kind}{num_int}%")
                fig_patterns.append(f"%{kind} {num_int}%")
        fig_doc_ids = figure_allowed_ids if figure_allowed_ids else allowed_ids
        out.extend(
            _query_identifier_chunk_ids(
                conn,
                tenant_id,
                fig_doc_ids,
                fig_patterns,
                [],
                figures,
                quota - len(out),
                seen,
            )
        )
    return out


def _exact_query_match(query: str, text: str) -> bool:
    """判断切片正文是否精确包含归一化后的查询短语或编号+主题词组合。

    Args:
        query: 原始查询文本。
        text: 候选切片正文。

    Returns:
        命中完整短语或带编号的短多词组合时返回 True，否则返回 False。
    """
    norm_query = re.sub(r"\s+", " ", (query or "").strip()).lower()
    norm_text = re.sub(r"\s+", " ", (text or "").strip()).lower()
    if len(norm_query) < 4 or not norm_text:
        return False
    if norm_query in norm_text:
        return True
    tokens = norm_query.split(" ")
    if (
        2 <= len(tokens) <= 4
        and any(re.search(r"[0-9-]", token) for token in tokens)
        and all(len(token) >= 2 and token in norm_text for token in tokens)
    ):
        return True
    return False


def _ranks(scores):
    """把分值数组转换为从 1 起的平均并列排名数组（同分等权，不受 SQL 行序偏置）。

    Args:
        scores: 各候选的分值数组。

    Returns:
        与输入等长、从 1 起的浮点平均排名数组。
    """
    arr = np.asarray(scores, dtype=np.float64)
    n = len(arr)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    order = np.argsort(-arr, kind="mergesort")
    sorted_vals = arr[order]
    ranks = np.empty(n, dtype=np.float64)
    i = 0
    while i < n:
        j = i + 1
        while j < n and sorted_vals[j] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        ranks[order[i:j]] = avg_rank
        i = j
    return ranks


def _semantic_matrix(conn, tenant_id, chunks, dim):
    """返回与 chunks 对齐的向量矩阵及存在标记；缺失向量仅在内存补算，不在热检索路径同步写库。"""
    try:
        mats = [to_vector(c.get("embedding")) for c in chunks]
        mats = [v if (v is not None and len(v) == dim) else None for v in mats]
        missing = [i for i, v in enumerate(mats) if v is None]
        if missing:
            picked = missing[:BACKFILL_LIMIT]
            vecs = encode_index(
                conn,
                tenant_id,
                [(chunks[i].get("doc_title"), chunks[i]["text"]) for i in picked],
            )
            if vecs is None:
                return None
            for i, v in zip(picked, vecs):
                mats[i] = np.asarray(v, dtype="float32")
        rows = [m for m in mats if m is not None]
        if not rows:
            return None
        return np.stack(rows), [m is not None for m in mats]
    except Exception as exc:
        record_diagnostic("retrieval.score", "fallback", exc)
        return None


def _rrf_from_ranks(rank_map: dict, chunks: list) -> np.ndarray:
    """把稀疏召回名次表直接转换为单次 RRF 分值；未上榜切片贡献为 0。"""
    out = np.zeros(len(chunks), dtype=np.float64)
    if not rank_map:
        return out
    for i, c in enumerate(chunks):
        rank = rank_map.get(c["id"])
        if rank is not None:
            out[i] = 1.0 / (RRF_K + rank)
    return out


def _rerank_text(title: str, text: str, max_chars: int) -> str:
    """将文档标题附于正文之后再精排：补齐无标题切片归属信号的同时不稀释正文开头注意力。"""
    t = (title or "").strip()
    if not t:
        return text[:max_chars]
    suffix = f"\n{t}"
    if len(suffix) >= max_chars:
        return text[:max_chars]
    return f"{text[: max_chars - len(suffix)]}{suffix}"


class BgeRerankStrategy:
    """基于本地 BGE 交叉编码服务的默认检索精排策略。"""

    def score(self, query: str, passages: list[str]) -> list[float]:
        """调用本地精排客户端为候选片段计算相关性分值。"""
        from taozhi.infrastructure.knowledge.embedding import rerank as rerank_client

        return [float(val) for val in rerank_client(query, passages)]


DEFAULT_RERANK_STRATEGY = BgeRerankStrategy()


def _rerank_order(
    query,
    chunks,
    fused,
    allowed=None,
    trace_out: dict[str, Any] | None = None,
    *,
    cfg: Config | None = None,
    explicit_doc_ids: set[str] | None = None,
    rerank_strategy: Any = None,
):
    """RRF 融合后的候选精排，返回 [(下标, 精排分或 None)]，输入附带文档标题以消除盲区。"""
    cfg = cfg or load_config()
    fused_order = [int(i) for i in np.argsort(-fused, kind="mergesort") if fused[i] >= RRF_FLOOR]
    if not fused_order:
        fused_order = [int(i) for i in np.argsort(-fused, kind="mergesort")]
    if not cfg.rerank_enabled or len(fused_order) < 2:
        if trace_out is not None:
            trace_out.update(rerank_ms=0, rerank_used=False, rerank_fallback=False)
        return [(i, None) for i in fused_order]
    cand = fused_order[: cfg.rerank_candidates]
    t0 = time.perf_counter()
    try:
        strategy = rerank_strategy or DEFAULT_RERANK_STRATEGY
        rerank_texts = [
            _rerank_text(chunk_title(chunks[i], allowed), chunks[i]["text"], cfg.rerank_chars)
            for i in cand
        ]
        scores = np.asarray(strategy.score(query, rerank_texts), dtype="float32")
        adjusted = scores.astype(np.float64).copy()
        codes, figures = extract_exact_identifiers(query)
        unique_codes = [code for code in codes if code.count("-") >= 2]
        for j in range(len(cand)):
            if float(scores[j]) < cfg.rerank_min_score:
                continue
            chunk_text = str(chunks[cand[j]].get("text") or "")
            doc_id = str(chunks[cand[j]].get("document_id") or "")
            explicit_fig_scope = not explicit_doc_ids or doc_id in explicit_doc_ids
            code_hit, fig_hit = _match_exact_identifiers(codes, figures, chunk_text)
            if unique_codes and _match_exact_identifiers(unique_codes, [], chunk_text)[0]:
                adjusted[j] += _EXACT_UNIQUE_CODE_RERANK_BOOST
            elif code_hit:
                adjusted[j] += _EXACT_CODE_RERANK_BOOST
            if fig_hit and explicit_fig_scope:
                adjusted[j] += _EXACT_FIGURE_RERANK_BOOST
            if _exact_query_match(query, chunk_text):
                adjusted[j] += _EXACT_PHRASE_RERANK_BOOST
        if trace_out is not None:
            trace_out.update(
                rerank_ms=int((time.perf_counter() - t0) * 1000),
                rerank_used=True,
                rerank_fallback=False,
            )
        return [(cand[j], float(adjusted[j])) for j in np.argsort(-adjusted, kind="mergesort")]
    except Exception as exc:
        record_diagnostic("retrieval.rerank", "fallback", exc)
        if trace_out is not None:
            trace_out.update(
                rerank_ms=int((time.perf_counter() - t0) * 1000),
                rerank_used=False,
                rerank_fallback=True,
            )
        return [(i, None) for i in cand]


_SECTION_PREFIX_RE = re.compile(r"^\[([^\n\]]+)\]\n")


def _split_section_prefix(text: str) -> tuple[str, str]:
    """拆分切片开头的章节面包屑标签与正文。"""
    matched = _SECTION_PREFIX_RE.match(text)
    if not matched:
        return "", text
    return matched.group(1).strip(), text[matched.end() :]


def _merge_neighbor_context(
    raw_text: str,
    prev_txt: str,
    next_txt: str,
    max_chars: int,
    *,
    allow_prev_cross_section: bool = False,
    allow_next_cross_section: bool = False,
) -> str:
    """按同章节或同物理页边界拼合相邻切片上下文，去除重叠段落/重叠句并控制总长度。"""
    curr_sec, curr_body = _split_section_prefix(raw_text)
    curr_first = curr_body.strip().splitlines()[0].strip() if curr_body.strip() else ""
    curr_last = curr_body.strip().splitlines()[-1].strip() if curr_body.strip() else ""
    budget_left = max(0, max_chars - len(raw_text) - 8)
    if budget_left < 40:
        return raw_text
    parts: list[str] = []
    if prev_txt:
        prev_sec, prev_body = _split_section_prefix(prev_txt)
        same_section = allow_prev_cross_section or not curr_sec or prev_sec == curr_sec
        if same_section and prev_body.strip() and prev_body.strip() not in raw_text:
            lines = [
                ln for ln in prev_body.splitlines() if ln.strip() and ln.strip() not in raw_text
            ]
            tail_source = "\n".join(lines).strip()
            if curr_first and tail_source.endswith(curr_first):
                tail_source = tail_source[: -len(curr_first)].strip()
            if len(tail_source) >= 8:
                tail = tail_source[-min(len(tail_source), budget_left // 2) :].strip()
                if tail:
                    parts.append(tail)
                    budget_left -= len(tail)
    parts.append(raw_text)
    if next_txt and budget_left >= 40:
        next_sec, next_body = _split_section_prefix(next_txt)
        same_section = allow_next_cross_section or not next_sec or curr_sec == next_sec
        if same_section and next_body.strip() and next_body.strip() not in raw_text:
            lines = [
                ln for ln in next_body.splitlines() if ln.strip() and ln.strip() not in raw_text
            ]
            head_source = "\n".join(lines).strip()
            if curr_last and head_source.startswith(curr_last):
                head_source = head_source[len(curr_last) :].strip()
            if len(head_source) >= 8:
                head = head_source[: min(len(head_source), budget_left)].strip()
                if head:
                    parts.append(head)
    return "\n".join(parts)


def _neighbor_context_map(
    conn: Any, tenant_id: str, selected_chunks: list[dict]
) -> dict[str, tuple[str, str, bool, bool]]:
    """为高分命中切片读取同文档同版本相邻序号（ordinal ± 1）片段及同页标记。"""
    if conn is None or not selected_chunks:
        return {}
    targets: dict[tuple[str, int], set[int]] = {}
    for c in selected_chunks:
        ordinal = c.get("ordinal")
        doc_id = c.get("document_id")
        version = c.get("version")
        if doc_id is None or version is None or not isinstance(ordinal, int):
            continue
        bucket = targets.setdefault((str(doc_id), int(version)), set())
        if ordinal > 0:
            bucket.add(ordinal - 1)
        bucket.add(ordinal + 1)
        bucket.add(ordinal + 2)
    if not targets:
        return {}
    by_coord: dict[tuple[str, int, int], tuple[str, int]] = {}
    doc_ids = list({doc_id for doc_id, _ in targets})
    ordinals = sorted({ord_val for s in targets.values() for ord_val in s})
    try:
        with conn.transaction():
            rows = fetch_all(
                conn,
                "SELECT document_id,version,ordinal,page,text FROM chunks "
                "WHERE tenant_id=%s AND document_id=ANY(%s) AND ordinal=ANY(%s)",
                (tenant_id, doc_ids, ordinals),
            )
        for row in rows:
            raw_ver = row.get("version")
            raw_ord = row.get("ordinal")
            ver = int(raw_ver) if raw_ver is not None else -1
            ord_val = int(raw_ord) if raw_ord is not None else -1
            if (str(row.get("document_id")), ver) not in targets:
                continue
            coord = (str(row.get("document_id")), ver, ord_val)
            if coord in by_coord or not row.get("text"):
                continue
            by_coord[coord] = (str(row["text"]), int(row.get("page") or 0))
    except Exception as exc:
        record_diagnostic("retrieval.search", "skipped", exc)
        return {}
    out: dict[str, tuple[str, str, bool, bool]] = {}
    for c in selected_chunks:
        ordinal = c.get("ordinal")
        if not isinstance(ordinal, int):
            continue
        doc_id = str(c["document_id"])
        version = int(c["version"])
        curr_page = int(c.get("page") or 0)
        prev_txt, prev_page = (
            by_coord.get((doc_id, version, ordinal - 1), ("", 0)) if ordinal > 0 else ("", 0)
        )
        next_txt, next_page = by_coord.get((doc_id, version, ordinal + 1), ("", 0))
        next2_txt, next2_page = by_coord.get((doc_id, version, ordinal + 2), ("", 0))
        if curr_page > 0 and next_page == curr_page and next2_page == curr_page and next2_txt:
            _, next2_body = _split_section_prefix(next2_txt)
            next2_clean = next2_body.strip()
            if next2_clean and next2_clean not in next_txt:
                next_txt = f"{next_txt}\n\n{next2_clean}" if next_txt else next2_clean
        if prev_txt or next_txt:
            out[str(c["id"])] = (
                prev_txt,
                next_txt,
                bool(curr_page > 0 and prev_page == curr_page),
                bool(curr_page > 0 and next_page == curr_page),
            )
    return out


def _finalize(
    query,
    chunks,
    fused,
    limit,
    allowed,
    p,
    trace_out: dict[str, Any] | None = None,
    *,
    cfg: Config | None = None,
    conn: Any = None,
    explicit_doc_ids: set[str] | None = None,
):
    """结果装配：带标题精排 → 低分过滤 → 版本/多实体排序校正 → 同文档限流 → 文本去重 → 相邻上下文扩展。"""
    cfg = cfg or load_config()
    ranked = _rerank_order(
        query,
        chunks,
        fused,
        allowed=allowed,
        trace_out=trace_out,
        cfg=cfg,
        explicit_doc_ids=explicit_doc_ids,
    )
    top = next((s for _, s in ranked if s is not None), None)
    if top is not None:
        floor = max(cfg.rerank_min_score, top * cfg.rerank_relative)
        kept = [(i, s) for i, s in ranked if s is not None and s >= floor]
        ranked = kept or ranked[:1]

    ranked = apply_recency_tiebreak(
        query, ranked, chunks, allowed, float(getattr(cfg, "recency_boost", 0.08))
    )
    ranked = apply_entity_diversity(
        query,
        ranked,
        chunks,
        allowed,
        limit,
        cfg.max_chunks_per_doc,
        int(getattr(cfg, "entity_quota", 2)),
    )

    ordered_chunks = [chunks[int(i)] for i, _ in ranked]
    deduped_ids = {c["id"] for c in dedup_chunks_by_text(ordered_chunks)}
    ranked = [(i, score) for i, score in ranked if chunks[int(i)]["id"] in deduped_ids]
    if trace_out is not None:
        trace_out["rerank_count"] = len(ranked)

    per_doc: dict[str, int] = {}
    picked: list[tuple[dict, float | None, float]] = []
    for i, score in ranked:
        if len(picked) >= limit:
            break
        c = chunks[int(i)]
        d = allowed.get(c["document_id"])
        if d is None:
            continue
        doc_cap = (
            _explicit_doc_cap(cfg.max_chunks_per_doc, len(explicit_doc_ids))
            if explicit_doc_ids and str(d["id"]) in explicit_doc_ids
            else cfg.max_chunks_per_doc
        )
        if per_doc.get(d["id"], 0) >= doc_cap:
            continue
        per_doc[d["id"]] = per_doc.get(d["id"], 0) + 1
        picked.append((c, score, float(fused[i])))

    neighbor_map = _neighbor_context_map(conn, p.tenant_id, [c for c, _, _ in picked])
    result = []
    for c, score, fused_score in picked:
        d = allowed[c["document_id"]]
        raw_text = c["text"]
        prev_txt, next_txt, prev_same_page, next_same_page = neighbor_map.get(
            str(c["id"]), ("", "", False, False)
        )
        if prev_txt or next_txt:
            raw_text = _merge_neighbor_context(
                raw_text,
                prev_txt,
                next_txt,
                cfg.quote_max_chars,
                allow_prev_cross_section=prev_same_page,
                allow_next_cross_section=next_same_page,
            )
        text = raw_text if p.superuser else redact(raw_text)
        truncated = len(text) > cfg.quote_max_chars
        if truncated:
            text = text[: cfg.quote_max_chars] + "…（正文过长已截断）"
        result.append(
            {
                "document_id": d["id"],
                "version": c["version"],
                "acl_version": d["acl_version"],
                "chunk_id": c["id"],
                "title": d["title"],
                "mime_type": d.get("mime_type") or "",
                "quote": text,
                "page": c["page"],
                "level": d["level"],
                "node_id": d["node_id"],
                "tenant_id": p.tenant_id,
                "ai_allowed": d["ai_allowed"],
                "score": round(fused_score, 4),
                "kind": "document",
                "rerank_score": None if score is None else round(score, 4),
                "truncated": truncated,
            }
        )
    if trace_out is not None:
        trace_out["final_count"] = len(result)
    return result


def _ann_gate(
    chunks,
    vecs,
    qv,
    max_dist,
    hyde_vec=None,
    *,
    query: str = "",
    lexical_keep_ids: set[str] | None = None,
):
    """ANN 距离闸门（两级判定）：启用 HyDE 时按 query/HyDE 最小余弦距离判别相关性，并对精确短语或高顺位词法命中豁免。"""
    if qv is None and hyde_vec is None:
        return chunks, vecs
    q = np.asarray(qv, dtype="float32").reshape(-1) if qv is not None else None
    hq = np.asarray(hyde_vec, dtype="float32").reshape(-1) if hyde_vec is not None else None

    def _d(v):
        """计算候选向量到 query / HyDE 向量的最小余弦距离。"""
        if v is None or len(v) != SEMANTIC_DIM:
            return None
        dists = []
        if q is not None and len(q) == SEMANTIC_DIM:
            dists.append(1.0 - float(v @ q))
        if hq is not None and len(hq) == SEMANTIC_DIM:
            dists.append(1.0 - float(v @ hq))
        return min(dists) if dists else None

    dists = [_d(v) for v in vecs]
    known = [d for d in dists if d is not None]
    if not known:
        return chunks, vecs
    exact_hits = [
        bool(query) and _exact_query_match(query, str(c.get("text") or "")) for c in chunks
    ]
    if min(known) > max_dist and not any(exact_hits):
        return [], []
    ceiling = max(max_dist, min(known) + GATE_MARGIN)
    keep = [
        i
        for i, d in enumerate(dists)
        if d is None
        or d <= ceiling
        or exact_hits[i]
        or (lexical_keep_ids is not None and str(chunks[i].get("id")) in lexical_keep_ids)
    ]
    return [chunks[i] for i in keep], [vecs[i] for i in keep]


def _pg_ann(conn, tenant_id, allowed_ids, qv, size=200):
    """PG pgvector ANN（HNSW 近似近邻）：调高 ef_search 并在支持时开启迭代扫描。"""
    with conn.transaction():
        try:
            with conn.transaction():
                conn.execute("SET LOCAL hnsw.ef_search = 100")
        except Exception:
            pass
        try:
            with conn.transaction():
                conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        except Exception:
            pass
        rows = fetch_all(
            conn,
            """SELECT c.id FROM chunks c JOIN documents d ON d.id=c.document_id AND COALESCE(d.published_version, d.current_version)=c.version
            WHERE c.tenant_id=%s AND c.document_id=ANY(%s) AND c.embedding IS NOT NULL
            ORDER BY c.embedding <=> %s::vector LIMIT %s""",
            (tenant_id, list(allowed_ids), qv, size),
        )
    return {r["id"]: rank for rank, r in enumerate(rows, 1)}


def _mention_chunk_ids(
    conn, tenant_id: str, allowed_ids: list, entities: list[str], quota: int
) -> list[str]:
    """按提问中的多实体查询 knowledge_mentions，补充高概率专属文档切片进入第一阶段候选。"""
    if len(entities) < 2 or not allowed_ids or quota <= 0:
        return []
    out: list[str] = []
    for ent in entities:
        rows = fetch_all(
            conn,
            "SELECT f.chunk_id FROM knowledge_mentions f "
            "JOIN documents d ON d.id=f.document_id AND COALESCE(d.published_version, d.current_version)=f.version "
            "WHERE f.tenant_id=%s AND f.document_id=ANY(%s) AND UPPER(f.entity)=%s LIMIT %s",
            (tenant_id, allowed_ids, ent.upper(), quota),
        )
        for r in rows:
            if r["chunk_id"] not in out:
                out.append(r["chunk_id"])
    return out


def _lexical_signals(query: str, chunks: list, tfidf_features: int) -> tuple:
    """共享词法信号计算（词重叠率 + 字符 n-gram TF-IDF 余弦 + 分词列表），消除快慢路径重复逻辑。"""
    tokens = [tokenize_zh(c["text"]) for c in chunks]
    terms = tokenize_zh(query)
    termset = set(terms)
    overlap = np.asarray([len(termset.intersection(ts)) / max(1, len(termset)) for ts in tokens])
    try:
        model = TfidfVectorizer(analyzer="char", ngram_range=(2, 4), max_features=tfidf_features)
        vectors = model.fit_transform([c["text"] for c in chunks])
        dense = cosine_similarity(model.transform([query]), vectors).reshape(-1)
    except ValueError:
        dense = np.zeros(len(chunks))
    return tokens, terms, overlap, dense


_QUOTED_TITLE = re.compile(r"《([^》]{2,100})》")
_MULTI_PART_QUERY_RE = re.compile(r"先.{1,40}再|版本切换|留痕")


def _is_multi_part_query(query: str) -> bool:
    """判断问句是否含多跳或跨文档子问，避免按单一书名号标题误裁关联制度文档。"""
    return (query.count("？") + query.count("?")) >= 2 or bool(_MULTI_PART_QUERY_RE.search(query))


def _title_matches_explicit(
    title: str, explicit_titles: list[str] | tuple[str, ...] | None
) -> bool:
    """判定文档标题是否命中显式点名标题列表（去空白后双向包含）。"""
    norm_title = re.sub(r"\s+", "", str(title or ""))
    if not norm_title or not explicit_titles:
        return False
    candidates = [re.sub(r"\s+", "", t) for t in explicit_titles if t and t.strip()]
    return any(candidate in norm_title or norm_title in candidate for candidate in candidates)


def _explicit_title_document_ids(
    query: str,
    allowed: dict[str, dict],
    preferred_titles: list[str] | None = None,
) -> list[str]:
    """从问题中的书名号或规划标题提取明确文档标题，命中授权文档时返回其编号。

    Args:
        query: 用户问题。
        allowed: 当前主体可读的已发布文档映射。
        preferred_titles: 查询规划器提取的目标文档标题。

    Returns:
        标题明确命中的文档编号列表；无命中时返回空列表。
    """
    candidates = [*(_QUOTED_TITLE.findall(query)), *(preferred_titles or ())]
    titles = [value for value in candidates if value and value.strip()]
    if not titles:
        return []
    return [
        str(document_id)
        for document_id, document in allowed.items()
        if _title_matches_explicit(str(document.get("title") or ""), titles)
    ]


def _coerce_date(value: Any) -> date | None:
    """将数据库或字典中的日期字段安全转换为 date 对象。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _filter_documents_by_metadata(
    allowed: dict[str, dict],
    metadata_filters: dict[str, Any] | None,
    *,
    today: date | None = None,
) -> tuple[dict[str, dict], bool]:
    """在 ES 与 pgvector 召回前执行时效生命周期与业务渠道前置过滤。

    非历史意图默认过滤已废止/已过期文档且永不回放；若显式渠道过滤导致零命中，
    安全回退到现行有效全集并返回 relaxed=True，不放行过期文档。
    """
    if not allowed:
        return allowed, False
    filters = metadata_filters or {}
    include_expired = bool(filters.get("include_expired"))
    channel_query = str(filters.get("channel") or "").strip().lower()
    ref_day = today or date.today()

    if include_expired:
        lifecycle_ok = allowed
    else:
        lifecycle_ok = {}
        for doc_id, doc in allowed.items():
            status = str(doc.get("lifecycle_status") or "active").strip().lower()
            if status in {"superseded", "expired"}:
                continue
            eff = _coerce_date(doc.get("effective_from"))
            exp = _coerce_date(doc.get("expires_at"))
            if eff is not None and eff > ref_day:
                continue
            if exp is not None and exp < ref_day:
                continue
            lifecycle_ok[doc_id] = doc

    if not channel_query or not lifecycle_ok:
        return lifecycle_ok, False

    channel_matched: dict[str, dict] = {}
    for doc_id, doc in lifecycle_ok.items():
        doc_channel = str(doc.get("channel") or "").strip().lower()
        if (
            not doc_channel
            or doc_channel in {"all", "通用"}
            or channel_query in doc_channel
            or doc_channel in channel_query
        ):
            channel_matched[doc_id] = doc
    if channel_matched:
        return channel_matched, False
    return lifecycle_ok, True


def search_documents(
    conn,
    p,
    query,
    limit=8,
    hyde_vector=None,
    trace_out: dict[str, Any] | None = None,
    doc_id_prefix: str | None = None,
    preferred_titles: list[str] | None = None,
    metadata_filters: dict[str, Any] | None = None,
):
    """授权文档集内执行元数据前置过滤与混合检索（ES BM25 + PG pgvector + 词重叠 + TF-IDF + HyDE）。"""
    local_trace: dict[str, Any] = trace_out if trace_out is not None else {}
    with node_span("knowledge.search", "RETRIEVER") as span:
        documents = _search_authorized_documents(
            conn,
            p,
            query,
            limit,
            hyde_vector,
            local_trace,
            doc_id_prefix,
            preferred_titles,
            metadata_filters,
        )
        record_retrieval(len(documents))
        if span is not None:
            span.set_attribute("retrieval.result_count", len(documents))
            for key in (
                "bm25_count",
                "ann_count",
                "hyde_count",
                "fused_count",
                "rerank_count",
                "final_count",
            ):
                if key in local_trace:
                    span.set_attribute(f"retrieval.{key}", int(local_trace[key]))
        return documents


def search_documents_multi(
    conn,
    p,
    queries: list[str],
    limit: int = 8,
    *,
    preferred_titles: list[str] | None = None,
    hyde_vector=None,
    trace_out: dict[str, Any] | None = None,
    metadata_filters: dict[str, Any] | None = None,
) -> list[dict]:
    """对拆解后的多子查询分别检索并以 RRF 融合排序，保持同一事务连接安全执行。"""
    cleaned: list[str] = []
    for q in queries:
        item = str(q or "").strip()
        if item and item not in cleaned:
            cleaned.append(item)
    if not cleaned:
        return []
    if len(cleaned) == 1:
        return search_documents(
            conn,
            p,
            cleaned[0],
            limit,
            hyde_vector=hyde_vector,
            trace_out=trace_out,
            preferred_titles=preferred_titles,
            metadata_filters=metadata_filters,
        )
    sub_results: list[list[dict]] = []
    agg: dict[str, Any] = {
        "embed_ms": 0,
        "es_ms": 0,
        "pg_ann_ms": 0,
        "hyde_ann_ms": 0,
        "rerank_ms": 0,
        "total_ms": 0,
        "es_used": False,
        "es_fallback": False,
        "rerank_used": False,
        "rerank_fallback": False,
        "ann_blocked": True,
        "bm25_count": 0,
        "ann_count": 0,
        "hyde_count": 0,
        "fused_count": 0,
        "rerank_count": 0,
        "final_count": 0,
    }
    all_explicit_titles = list(
        dict.fromkeys(
            [
                *(preferred_titles or ()),
                *(t for q in cleaned[:3] for t in extract_explicit_titles(q)),
            ]
        )
    )
    for sub_q in cleaned[:3]:
        sub_tr: dict[str, Any] = {}
        sub_titles = extract_explicit_titles(sub_q)
        rows = search_documents(
            conn,
            p,
            sub_q,
            limit,
            hyde_vector=hyde_vector,
            trace_out=sub_tr,
            preferred_titles=sub_titles or all_explicit_titles or None,
            metadata_filters=metadata_filters,
        )
        sub_results.append(rows)
        for ms_key in ("embed_ms", "es_ms", "pg_ann_ms", "hyde_ann_ms", "rerank_ms", "total_ms"):
            agg[ms_key] += int(sub_tr.get(ms_key, 0))
        for cnt_key in ("bm25_count", "ann_count", "hyde_count", "fused_count", "rerank_count"):
            agg[cnt_key] += int(sub_tr.get(cnt_key, 0))
        agg["es_used"] = agg["es_used"] or bool(sub_tr.get("es_used"))
        agg["es_fallback"] = agg["es_fallback"] or bool(sub_tr.get("es_fallback"))
        agg["rerank_used"] = agg["rerank_used"] or bool(sub_tr.get("rerank_used"))
        agg["rerank_fallback"] = agg["rerank_fallback"] or bool(sub_tr.get("rerank_fallback"))
        agg["ann_blocked"] = agg["ann_blocked"] and bool(sub_tr.get("ann_blocked"))

    rrf_scores: dict[str, float] = {}
    best_rerank: dict[str, float | None] = {}
    best_doc: dict[str, dict] = {}
    for round_docs in sub_results:
        seen_chunk: set[str] = set()
        for rank, doc in enumerate(round_docs, start=1):
            cid = str(doc["chunk_id"])
            if cid in seen_chunk:
                continue
            seen_chunk.add(cid)
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
            r_score = doc.get("rerank_score")
            if r_score is not None:
                prev_r = best_rerank.get(cid)
                best_rerank[cid] = float(r_score) if prev_r is None else max(prev_r, float(r_score))
            if cid not in best_doc or float(doc.get("score") or 0.0) > float(
                best_doc[cid].get("score") or 0.0
            ):
                best_doc[cid] = doc

    ordered = sorted(
        rrf_scores,
        key=lambda cid: (
            round(rrf_scores[cid], 8),
            best_rerank.get(cid) if best_rerank.get(cid) is not None else -1.0,
        ),
        reverse=True,
    )
    cfg = load_config()
    candidates = [
        {
            **best_doc[cid],
            "score": round(rrf_scores[cid], 4),
            "rerank_score": best_rerank[cid]
            if best_rerank.get(cid) is not None
            else best_doc[cid].get("rerank_score"),
        }
        for cid in ordered
    ]
    deduped_chunks = dedup_chunks_by_text(
        [{"id": doc["chunk_id"], "text": doc["quote"]} for doc in candidates]
    )
    keep_ids = {item["id"] for item in deduped_chunks}
    merged: list[dict[str, Any]] = []
    per_doc: dict[str, int] = {}
    for doc in candidates:
        if doc["chunk_id"] not in keep_ids:
            continue
        did = str(doc["document_id"])
        doc_cap = (
            _explicit_doc_cap(cfg.max_chunks_per_doc, len(all_explicit_titles))
            if _title_matches_explicit(str(doc.get("title") or ""), all_explicit_titles)
            else cfg.max_chunks_per_doc
        )
        if per_doc.get(did, 0) >= doc_cap:
            continue
        per_doc[did] = per_doc.get(did, 0) + 1
        merged.append(doc)
        if len(merged) >= limit:
            break
    agg["final_count"] = len(merged)
    if trace_out is not None:
        trace_out.update(agg)
    return merged


def _search_authorized_documents(
    conn,
    p,
    query,
    limit,
    hyde_vector,
    trace_out,
    doc_id_prefix,
    preferred_titles=None,
    metadata_filters=None,
):
    """在授权文档集内执行元数据前置过滤、并发混合召回与融合排序。"""
    t_total = time.perf_counter()
    tr: dict[str, Any] = {
        "embed_ms": 0,
        "es_ms": 0,
        "pg_ann_ms": 0,
        "hyde_ann_ms": 0,
        "rerank_ms": 0,
        "total_ms": 0,
        "es_used": False,
        "es_fallback": False,
        "rerank_used": False,
        "rerank_fallback": False,
        "ann_blocked": False,
        "metadata_filter_relaxed": False,
        "bm25_count": 0,
        "ann_count": 0,
        "hyde_count": 0,
        "fused_count": 0,
        "rerank_count": 0,
        "final_count": 0,
    }
    try:
        cfg = load_config()
        allowed = readable_published_documents(conn, p, doc_id_prefix)
        allowed, relaxed = _filter_documents_by_metadata(allowed, metadata_filters)
        tr["metadata_filter_relaxed"] = relaxed
        if relaxed:
            record_diagnostic("retrieval.metadata_filter", "fallback")
        if not allowed:
            return []
        explicit_ids = _explicit_title_document_ids(query, allowed, preferred_titles)
        if explicit_ids and not _is_multi_part_query(query):
            allowed = {key: value for key, value in allowed.items() if str(key) in explicit_ids}

        def _fetch_query_vec() -> tuple[Any, int]:
            """执行查询向量编码并返回 (向量, 耗时毫秒)。"""
            t_start = time.perf_counter()
            vec = None
            try:
                from taozhi.infrastructure.knowledge.embedding import (
                    available as embed_available,
                    encode_query,
                )

                if embed_available():
                    vec = encode_query(query)
                else:
                    record_diagnostic("retrieval.embedding_unavailable", "fallback")
            except Exception as exc:
                record_diagnostic("retrieval.embedding", "fallback", exc)
                vec = None
            return vec, int((time.perf_counter() - t_start) * 1000)

        def _fetch_es_bm25() -> tuple[dict | None, bool, bool, int]:
            """执行 Elasticsearch BM25 检索并返回 (名次映射, es_used, es_fallback, 耗时毫秒)。"""
            t_start = time.perf_counter()
            rank_map = None
            used = False
            fallback = False
            try:
                from taozhi.infrastructure.knowledge import es_index

                if cfg.es_enabled:
                    rank_map = es_index.search_bm25(
                        p.tenant_id,
                        list(allowed),
                        query,
                        preferred_titles=preferred_titles,
                    )
                    used = True
                else:
                    fallback = True
            except Exception as exc:
                record_diagnostic("retrieval.lexical", "fallback", exc)
                rank_map = None
                fallback = True
            return rank_map, used, fallback, int((time.perf_counter() - t_start) * 1000)

        with ThreadPoolExecutor(max_workers=2) as pool:
            emb_future = pool.submit(copy_context().run, _fetch_query_vec)
            es_future = pool.submit(copy_context().run, _fetch_es_bm25)
            qv, tr["embed_ms"] = emb_future.result()
            bm25_rank, tr["es_used"], tr["es_fallback"], tr["es_ms"] = es_future.result()

        ann_rank = None
        hyde_rank = None
        if qv is not None:
            t_ann = time.perf_counter()
            try:
                ann_rank = _pg_ann(
                    conn, p.tenant_id, list(allowed), np.asarray(qv, dtype="float32").reshape(-1)
                )
            except Exception as exc:
                record_diagnostic("retrieval.vector", "skipped", exc)
                ann_rank = None
            tr["pg_ann_ms"] = int((time.perf_counter() - t_ann) * 1000)

        if hyde_vector is not None:
            t_hy = time.perf_counter()
            try:
                hyde_rank = _pg_ann(
                    conn,
                    p.tenant_id,
                    list(allowed),
                    np.asarray(hyde_vector, dtype="float32").reshape(-1),
                )
            except Exception as exc:
                record_diagnostic("retrieval.vector", "skipped", exc)
                hyde_rank = None
            tr["hyde_ann_ms"] = int((time.perf_counter() - t_hy) * 1000)

        tr["bm25_count"] = len(bm25_rank or {})
        tr["ann_count"] = len(ann_rank or {})
        tr["hyde_count"] = len(hyde_rank or {})

        codes, figures = extract_exact_identifiers(query)
        exact_chunk_ids = _exact_identifier_chunk_ids(
            conn,
            p.tenant_id,
            list(allowed),
            codes,
            figures,
            figure_allowed_ids=explicit_ids or None,
        )
        exact_rank = {cid: rank for rank, cid in enumerate(exact_chunk_ids, 1)}

        if bm25_rank or ann_rank or hyde_rank:
            entities = extract_entities(query)
            mention_ids = _mention_chunk_ids(
                conn, p.tenant_id, list(allowed), entities, int(getattr(cfg, "entity_quota", 2))
            )
            ids = list(
                dict.fromkeys(
                    exact_chunk_ids
                    + list(bm25_rank or {})
                    + list(ann_rank or {})
                    + list(hyde_rank or {})
                    + mention_ids
                )
            )
            chunks = fetch_all(
                conn,
                "SELECT c.*, d.title AS doc_title FROM chunks c "
                "JOIN documents d ON d.id=c.document_id AND COALESCE(d.published_version, d.current_version)=c.version "
                "WHERE c.tenant_id=%s AND c.document_id=ANY(%s) AND c.id=ANY(%s) "
                "ORDER BY c.document_id, c.ordinal",
                (p.tenant_id, list(allowed), ids),
            )
            if not chunks:
                return []
            vecs = [to_vector(c.get("embedding")) for c in chunks]
            pre_gate_n = len(chunks)
            chunks, vecs = _ann_gate(
                chunks,
                vecs,
                qv,
                cfg.ann_max_distance,
                hyde_vec=hyde_vector,
                query=query,
                lexical_keep_ids={str(cid) for cid in list(bm25_rank or ())[:20]}
                | set(exact_chunk_ids),
            )
            if pre_gate_n > 0 and not chunks:
                tr["ann_blocked"] = True
                return []
            tr["fused_count"] = len(chunks)
            tfidf_cap = int(getattr(cfg, "tfidf_max_features", Config.tfidf_max_features))
            _, _, overlap, dense = _lexical_signals(query, chunks, tfidf_cap)
            fused = (
                2.0 * _rrf_from_ranks(exact_rank, chunks)
                + _rrf_from_ranks(bm25_rank or {}, chunks)
                + _rrf_from_ranks(ann_rank or {}, chunks)
            )
            signals = [overlap, dense]
            if hyde_rank:
                fused += _rrf_from_ranks(hyde_rank, chunks)
            else:
                present = [v is not None and len(v) == SEMANTIC_DIM for v in vecs]
                if any(present) and hyde_vector is not None:
                    matrix = np.stack([v for v, ok in zip(vecs, present) if ok])
                    idx = [i for i, ok in enumerate(present) if ok]
                    hy = np.zeros(len(chunks))
                    hy[idx] = cosine_similarity(
                        matrix, np.asarray(hyde_vector, dtype="float32").reshape(1, -1)
                    ).reshape(-1)
                    signals.append(hy)
            for s in signals:
                if np.max(s) > np.min(s):
                    fused += 1.0 / (RRF_K + _ranks(s))
            return _finalize(
                query,
                chunks,
                fused,
                limit,
                allowed,
                p,
                trace_out=tr,
                cfg=cfg,
                conn=conn,
                explicit_doc_ids=set(explicit_ids) if explicit_ids else None,
            )

        chunks = fetch_all(
            conn,
            "SELECT c.*, d.title AS doc_title FROM chunks c "
            "JOIN documents d ON d.id=c.document_id AND COALESCE(d.published_version, d.current_version)=c.version "
            "WHERE c.tenant_id=%s AND c.document_id=ANY(%s) ORDER BY c.document_id, c.ordinal LIMIT 20000",
            (p.tenant_id, list(allowed)),
        )
        if not chunks:
            return []
        if qv is not None:
            vecs = [to_vector(c.get("embedding")) for c in chunks]
            pre_gate_n = len(chunks)
            chunks, vecs = _ann_gate(
                chunks,
                vecs,
                qv,
                cfg.ann_max_distance,
                hyde_vec=hyde_vector,
                query=query,
                lexical_keep_ids=set(exact_chunk_ids),
            )
            if pre_gate_n > 0 and not chunks:
                tr["ann_blocked"] = True
                return []
        tr["fused_count"] = len(chunks)
        tfidf_cap = int(getattr(cfg, "tfidf_max_features", Config.tfidf_max_features))
        tokens, terms, overlap, dense = _lexical_signals(query, chunks, tfidf_cap)
        scores = np.maximum(np.asarray(BM25Okapi(tokens).get_scores(terms)), 0)
        signals = [scores, dense, overlap]
        if qv is not None:
            try:
                packed = _semantic_matrix(conn, p.tenant_id, chunks, qv.shape[1])
                if packed is not None:
                    matrix, present = packed
                    vecs_list = [matrix[i] if present[i] else None for i in range(len(chunks))]
                    pre_n = len(chunks)
                    kept_chunks, _ = _ann_gate(
                        chunks,
                        vecs_list,
                        qv,
                        cfg.ann_max_distance,
                        hyde_vec=hyde_vector,
                        query=query,
                        lexical_keep_ids=set(exact_chunk_ids),
                    )
                    if pre_n > 0 and not kept_chunks:
                        tr["ann_blocked"] = True
                        return []
                    kept_map = {id(c): idx_old for idx_old, c in enumerate(chunks)}
                    if len(kept_chunks) < pre_n:
                        keep_rows = [kept_map[id(c)] for c in kept_chunks]
                        chunks = kept_chunks
                        matrix = matrix[keep_rows]
                        present = [present[i] for i in keep_rows]
                        scores = scores[keep_rows]
                        dense = dense[keep_rows]
                        overlap = overlap[keep_rows]
                        signals = [scores, dense, overlap]
                    idx = [i for i, ok in enumerate(present) if ok]
                    sem = np.zeros(len(chunks))
                    sem[idx] = cosine_similarity(matrix, qv).reshape(-1)
                    signals.append(sem)
                    if hyde_vector is not None:
                        hy = np.zeros(len(chunks))
                        hy[idx] = cosine_similarity(
                            matrix, np.asarray(hyde_vector, dtype="float32").reshape(1, -1)
                        ).reshape(-1)
                        signals.append(hy)
            except Exception as exc:
                record_diagnostic("retrieval.score", "fallback", exc)
        fused = 2.0 * _rrf_from_ranks(exact_rank, chunks)
        for s in signals:
            if np.max(s) > np.min(s):
                fused += 1.0 / (RRF_K + _ranks(s))
        return _finalize(
            query,
            chunks,
            fused,
            limit,
            allowed,
            p,
            trace_out=tr,
            cfg=cfg,
            conn=conn,
            explicit_doc_ids=set(explicit_ids) if explicit_ids else None,
        )
    finally:
        tr["total_ms"] = int((time.perf_counter() - t_total) * 1000)
        if trace_out is not None:
            trace_out.update(tr)
