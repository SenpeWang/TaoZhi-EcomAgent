"""Elasticsearch 检索索引：切片 BM25 召回（中文分词），权限过滤前置。

约定：
- 索引文档 id = chunk_id，与数据库 chunks 一一对应，重解析按 document_id+version 先删后写；
- ANN 向量检索已迁至 PostgreSQL pgvector（见 retriever.py），ES 只承担中文 BM25；
- 检索时把授权文档清单编译进 ES 过滤条件，未授权切片不进入召回面；
- ES 不可达时检索侧自动回落本地五信号链路，不阻断问答。
"""

from __future__ import annotations

import logging
import re
import threading

from taozhi.config import load_config
from taozhi.domain.entity_extraction import extract_exact_identifiers
from taozhi.domain.question_context import extract_explicit_titles

_LOG = logging.getLogger(__name__)
FALLBACK_ANALYZER = "cjk"
_CLIENT_LOCK = threading.Lock()
_ES_CLIENT = None
_ES_URL = ""


def _analyzers(es) -> tuple:
    """返回 (索引分析器, 查询分析器)；IK 插件缺失时确保回落内置 cjk。

    索引映射一经建立便不可更改，因此建索引前用探针请求确认分析器可用，
    避免在没有 analysis-ik 的集群上写入失败。
    """
    cfg = load_config()
    if cfg.es_analyzer == FALLBACK_ANALYZER:
        return cfg.es_analyzer, cfg.es_search_analyzer
    try:
        es.indices.analyze(analyzer=cfg.es_analyzer, text="分词探针")
        es.indices.analyze(analyzer=cfg.es_search_analyzer, text="分词探针")
        return cfg.es_analyzer, cfg.es_search_analyzer
    except Exception as exc:
        _LOG.warning("IK 分词器不可用，回落内置 cjk (%s): %s", type(exc).__name__, exc)
        return FALLBACK_ANALYZER, FALLBACK_ANALYZER


def index_mapping(es=None) -> dict:
    """构造索引映射；传入 ES 客户端时按其实际插件能力选择分析器。"""
    if es is None:
        es, _ = _client()
    analyzer, search_analyzer = _analyzers(es)
    return {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {
            "properties": {
                "tenant_id": {"type": "keyword"},
                "document_id": {"type": "keyword"},
                "version": {"type": "integer"},
                "ordinal": {"type": "integer"},
                "page": {"type": "integer"},
                "title": {"type": "text", "analyzer": analyzer, "search_analyzer": search_analyzer},
                "text": {"type": "text", "analyzer": analyzer, "search_analyzer": search_analyzer},
            }
        },
    }


def _client():
    """获取或初始化进程内复用连接池的 Elasticsearch 客户端。"""
    global _ES_CLIENT, _ES_URL
    from elasticsearch import Elasticsearch

    cfg = load_config()
    with _CLIENT_LOCK:
        if _ES_CLIENT is None or _ES_URL != cfg.es_url:
            old = _ES_CLIENT
            _ES_CLIENT = Elasticsearch(cfg.es_url, request_timeout=30, retry_on_timeout=True)
            _ES_URL = cfg.es_url
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
        return _ES_CLIENT, cfg.es_index


def available() -> bool:
    """检查 Elasticsearch 检索服务是否已启用且可连通。"""
    if not load_config().es_enabled:
        return False
    try:
        es, _ = _client()
        return bool(es.ping())
    except Exception as exc:
        _LOG.warning("Elasticsearch 不可用，检索回落本地链路（%s）", type(exc).__name__)
        return False


def ensure_index() -> None:
    """确保目标切片索引存在并等待主分片就绪。"""
    es, index = _client()
    if not es.indices.exists(index=index):
        try:
            es.indices.create(index=index, **index_mapping(es))
        except Exception as exc:
            if "resource_already_exists_exception" not in str(exc):
                raise
        es.cluster.health(index=index, wait_for_status="yellow", timeout="30s")


def drop_index() -> str | None:
    """删除切片索引（存在时），幂等兼容超时重试返回 404 的场景。

    Returns:
        被删除的索引名；索引本不存在时返回 None。
    """
    es, index = _client()
    if not es.indices.exists(index=index):
        return None
    try:
        es.indices.delete(index=index)
    except Exception as exc:
        if "index_not_found_exception" not in str(exc):
            raise
    return index


def index_chunks(rows) -> int:
    """批量写入 ES 切片索引，检查逐条错误并等待可读刷新（wait_for）。"""
    if not rows:
        return 0
    from elasticsearch.helpers import bulk

    es, index = _client()
    ensure_index()

    def _gen():
        """把 chunks 行转换为 ES bulk 写入动作。"""
        for r in rows:
            yield {
                "_index": index,
                "_id": r["id"],
                "_source": {
                    "tenant_id": r["tenant_id"],
                    "document_id": r["document_id"],
                    "version": r["version"],
                    "ordinal": r["ordinal"],
                    "page": r["page"],
                    "title": r.get("title") or "",
                    "text": r["text"],
                },
            }

    ok, errors = bulk(es, _gen(), raise_on_error=False, refresh="wait_for")
    if errors:
        raise RuntimeError(f"ES bulk 写入存在 {len(errors)} 条错误: {errors[:2]}")
    return int(ok)


def delete_chunks(document_id: str, version=None, *, tenant_id: str | None = None) -> None:
    """按文档标识及可选版本号与租户过滤从 ES 索引中删除对应切片。"""
    es, index = _client()
    if not es.indices.exists(index=index):
        return
    filters: list[dict] = [{"term": {"document_id": document_id}}]
    if tenant_id:
        filters.append({"term": {"tenant_id": tenant_id}})
    if version is not None:
        filters.append({"term": {"version": version}})
    es.delete_by_query(
        index=index,
        query={"bool": {"filter": filters}},
        conflicts="proceed",
        refresh=True,
    )


def search_bm25(
    tenant_id: str,
    allowed_doc_ids: list,
    query: str,
    size: int = 200,
    preferred_titles: list[str] | None = None,
) -> dict:
    """返回 {chunk_id: rank}（BM25 命中，rank 从 1 起）；权限过滤前置，支持指定标题加权。"""
    if not allowed_doc_ids:
        return {}
    es, index = _client()
    acl = {
        "bool": {
            "filter": [
                {"term": {"tenant_id": tenant_id}},
                {"terms": {"document_id": list(allowed_doc_ids)}},
            ]
        }
    }
    if query:
        should = [
            {"match_phrase": {"title": {"query": title, "boost": 3.0}}}
            for title in (preferred_titles or ())
            if title
        ]
        codes, figures = extract_exact_identifiers(query)
        for code in codes:
            should.append({"match_phrase": {"text": {"query": code, "boost": 4.0}}})
        if not (preferred_titles or extract_explicit_titles(query)):
            for fig in figures:
                kind = fig[0]
                num_part = re.sub(r"\D+", "", fig)
                should.append(
                    {"match_phrase": {"text": {"query": f"{kind}{num_part}", "boost": 4.0}}}
                )
                should.append(
                    {"match_phrase": {"text": {"query": f"{kind} {num_part}", "boost": 4.0}}}
                )
        bool_query: dict = {
            "must": [{"multi_match": {"query": query, "fields": ["text", "title^1.5"]}}],
            "filter": acl["bool"]["filter"],
        }
        if should:
            bool_query["should"] = should
        q = {"bool": bool_query}
    else:
        q = acl
    r = es.search(index=index, size=size, query=q, _source=False)
    return {hit["_id"]: rank for rank, hit in enumerate(r["hits"]["hits"], 1)}
