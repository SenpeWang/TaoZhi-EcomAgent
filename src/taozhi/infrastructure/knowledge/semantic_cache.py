"""复用可访问的已核验文档答复，校验租户、密级、主体、业务条件和脱敏范围。"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import numpy as np

from taozhi.config import Config, load_config
from taozhi.domain.entity_extraction import extract_entities
from taozhi.domain.privacy import redact
from taozhi.infrastructure.knowledge.embedding import (
    available as embedding_available,
    encode_query,
    model_signature,
    to_vector,
)
from taozhi.infrastructure.observability.tracing import record_diagnostic

logger = logging.getLogger("taozhi.interface.semantic_cache")


@dataclass
class CacheEntry:
    """语义缓存条目。"""

    id: str
    embedding: np.ndarray
    answer: str
    citations: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    input_level: int
    created_at: float
    hits: int = 0
    redacted: bool = False
    entities: tuple[str, ...] = field(default_factory=tuple)
    fact_question: bytes = b""
    acl_scope_hash: str = ""
    model_tag: str = ""
    tenant_epoch: int = 0


_BUSINESS_FACT = re.compile(
    r"本[店司款品]|我[司们店]|公司|内部|保修|质保|退换|七天|无理由|赔付|条款|政策|保价|退款|"
    r"报价|价格|定价|折扣|售价|底价|合同|供应商|采购|成本|毛利|利润|佣金|审批|制度|"
    r"库存|交期|账期|订单|运费|包邮|适配|兼容|型号|规格|切幅|尺寸|功率|支持|承诺|授权|"
    r"线上|线下|直营|经销|门店|平台|渠道|生效|今年|去年|明年|多久|几天|退货期|维修|"
    r"营业|上班|下班|值班|联系人|客服电话|供应链|售后|发票|赔偿|返利|[0-9]|"
    r"usb|type-c|蓝牙|bluetooth|gtin|sku|\bble\b",
    re.I,
)


def _fact_question(query: str) -> bytes:
    """涉及内部承诺或具体参数时，将缓存复用限定在同一问题。"""
    if not _BUSINESS_FACT.search(query):
        return b""
    normalized = unicodedata.normalize("NFKC", query).strip().rstrip("?。!").strip()
    return hashlib.sha256(normalized.encode()).digest()


def _norm_entities(query: str) -> tuple[str, ...]:
    """提取查询中的规范化型号/实体集合，阻止仅型号不同的问题跨命中缓存。"""
    return tuple(sorted({e.upper() for e in extract_entities(query)}))


class SemanticCache:
    """高性能线程安全、多副本可选持久化的语义缓存。"""

    def __init__(
        self,
        similarity_threshold: float | None = None,
        ttl_seconds: int | None = None,
        max_entries_per_tenant: int | None = None,
        pg_sync: bool = False,
    ) -> None:
        try:
            cfg = load_config()
        except Exception as exc:
            logger.warning("语义缓存读取配置失败，改用内置默认值（%s）", type(exc).__name__)
            cfg = None
        self.similarity_threshold = float(
            similarity_threshold
            if similarity_threshold is not None
            else getattr(cfg, "semantic_cache_threshold", Config.semantic_cache_threshold)
        )
        self.ttl_seconds = int(
            ttl_seconds
            if ttl_seconds is not None
            else getattr(cfg, "semantic_cache_ttl", Config.semantic_cache_ttl)
        )
        self.max_entries_per_tenant = int(
            max_entries_per_tenant
            if max_entries_per_tenant is not None
            else getattr(cfg, "semantic_cache_max_entries", Config.semantic_cache_max_entries)
        )
        self._pg_sync = bool(pg_sync)

        self._lock = threading.Lock()
        self._entries: dict[str, list[CacheEntry]] = {}
        self._matrices: dict[str, np.ndarray] = {}
        self._tenant_epochs: dict[str, int] = {}
        self._l1_generations: dict[str, int] = {}
        self._inflight: dict[str, threading.Event] = {}

        self._hits = 0
        self._misses = 0

    def acquire_inflight(
        self,
        tenant_id: str,
        acl_scope_hash: str,
        query: str,
        *,
        input_level: int = 1,
        allow_external: bool = True,
    ) -> tuple[str, threading.Event, bool]:
        """同一租户权限域、密级策略与归一化问句的进程内 single-flight 并发合并。"""
        norm_q = unicodedata.normalize("NFKC", query).strip().rstrip("?。!").strip()
        raw_key = (
            f"{tenant_id}|{acl_scope_hash}|{int(input_level)}|{int(bool(allow_external))}|{norm_q}"
        )
        key = hashlib.sha256(raw_key.encode()).hexdigest()
        with self._lock:
            existing = self._inflight.get(key)
            if existing is not None:
                return key, existing, False
            evt = threading.Event()
            self._inflight[key] = evt
            return key, evt, True

    def release_inflight(self, key: str, evt: threading.Event) -> None:
        """唤醒等待同问句的并发请求并清理 single-flight 槽位。"""
        with self._lock:
            if self._inflight.get(key) is evt:
                self._inflight.pop(key, None)
        evt.set()

    def _sync_epoch_unlocked(self, tenant_id: str, epoch: int | None) -> tuple[bool, bool]:
        """单调递增比对租户代际版本；返回 (是否升级清空, 来路代际是否有效)。"""
        if epoch is None:
            return False, True
        incoming = int(epoch)
        prev = self._tenant_epochs.get(tenant_id)
        if prev is not None and incoming < prev:
            return False, False
        changed = prev is not None and incoming > prev
        if changed:
            self._entries.pop(tenant_id, None)
            self._matrices.pop(tenant_id, None)
            self._l1_generations[tenant_id] = self._l1_generations.get(tenant_id, 0) + 1
        self._tenant_epochs[tenant_id] = incoming
        return changed, True

    def _rebuild_matrix(self, tenant_id: str) -> None:
        """重构租户向量矩阵，供矩阵点积批量加速。"""
        entries = self._entries.get(tenant_id, [])
        if not entries:
            self._matrices.pop(tenant_id, None)
        else:
            self._matrices[tenant_id] = np.vstack([e.embedding for e in entries])

    def _insert_l1_unlocked(self, tenant_id: str, entry: CacheEntry) -> None:
        """在持有锁的前提下写入进程内 L1 矩阵索引（去重、维度切换清理与 LRU 淘汰）。"""
        entries = self._entries.setdefault(tenant_id, [])
        if any(item.id == entry.id for item in entries):
            return
        if entries and len(entries[0].embedding) != len(entry.embedding):
            entries.clear()
            self._matrices.pop(tenant_id, None)
        if len(entries) >= self.max_entries_per_tenant:
            entries.sort(key=lambda x: (x.hits, x.created_at))
            entries.pop(0)
            entries.append(entry)
            self._rebuild_matrix(tenant_id)
        else:
            entries.append(entry)
            existing = self._matrices.get(tenant_id)
            row = entry.embedding.reshape(1, -1)
            self._matrices[tenant_id] = row if existing is None else np.vstack([existing, row])

    def _pg_lookup(
        self,
        tenant_id: str,
        q_vec: np.ndarray,
        acl_scope_hash: str,
        effective_tag: str,
        epoch: int | None = None,
        exclude_ids: set[str] | None = None,
    ) -> list[CacheEntry]:
        """跨副本回源查询 PostgreSQL semantic_cache_entries 表，返回达到阈值的所有候选条目。"""
        if not self._pg_sync:
            return []
        candidates: list[CacheEntry] = []
        try:
            from taozhi.infrastructure.persistence.database import database_connection, fetch_all

            where = "WHERE tenant_id=%s AND acl_scope_hash=%s AND model_tag=%s AND expires_at>now()"
            params: list[Any] = [tenant_id, acl_scope_hash, effective_tag]
            if epoch is not None:
                where += " AND tenant_epoch=%s"
                params.append(int(epoch))
            if exclude_ids:
                where += " AND NOT (entry_id = ANY(%s))"
                params.append(list(exclude_ids))
            params.append(q_vec)
            with database_connection() as conn:
                with conn.transaction():
                    rows = fetch_all(
                        conn,
                        "SELECT entry_id,embedding,response_payload,doc_ids,tenant_epoch,hits,"
                        "EXTRACT(EPOCH FROM (expires_at - now())) AS remaining_ttl "
                        "FROM semantic_cache_entries "
                        f"{where} "
                        "ORDER BY embedding <=> %s::vector LIMIT 20",
                        tuple(params),
                    )
            now_mono = time.monotonic()
            for row in rows:
                emb = to_vector(row.get("embedding"))
                if emb is None or len(emb) != len(q_vec):
                    continue
                if float(np.dot(emb, q_vec)) < self.similarity_threshold:
                    continue
                payload = row.get("response_payload") or {}
                rem_ttl = row.get("remaining_ttl")
                age_offset = (
                    max(0.0, float(self.ttl_seconds) - max(0.0, float(rem_ttl)))
                    if rem_ttl is not None
                    else 0.0
                )
                candidates.append(
                    CacheEntry(
                        id=str(row["entry_id"]),
                        embedding=emb,
                        answer=str(payload.get("answer") or ""),
                        citations=list(payload.get("citations") or []),
                        sources=list(payload.get("sources") or []),
                        input_level=int(payload.get("input_level") or 1),
                        created_at=now_mono - age_offset,
                        hits=int(row.get("hits") or 0),
                        redacted=bool(payload.get("redacted", False)),
                        entities=tuple(payload.get("entities") or ()),
                        fact_question=bytes.fromhex(payload["fact_question_hex"])
                        if payload.get("fact_question_hex")
                        else b"",
                        acl_scope_hash=acl_scope_hash,
                        model_tag=effective_tag,
                        tenant_epoch=int(row.get("tenant_epoch") or 0),
                    )
                )
        except Exception as exc:
            record_diagnostic("storage.semantic_cache", "fallback", exc)
        return candidates

    def _pg_touch_hit(self, tenant_id: str, entry_id: str) -> None:
        """尽最大努力递增 PostgreSQL 共享语义缓存条目命中次数。"""
        if not self._pg_sync:
            return
        try:
            from taozhi.infrastructure.persistence.database import database_connection

            with database_connection() as conn, conn.transaction():
                conn.execute(
                    "UPDATE semantic_cache_entries SET hits = hits + 1 WHERE tenant_id=%s AND entry_id=%s",
                    (tenant_id, entry_id),
                )
        except Exception as exc:
            record_diagnostic("storage.semantic_cache", "skipped", exc)

    def _pg_evict_stale_epoch(self, tenant_id: str, epoch: int) -> None:
        """租户代际升级后清理旧纪元 PostgreSQL 共享缓存条目。"""
        if not self._pg_sync:
            return
        try:
            from taozhi.infrastructure.persistence.database import database_connection

            with database_connection() as conn, conn.transaction():
                conn.execute(
                    "DELETE FROM semantic_cache_entries WHERE tenant_id=%s AND tenant_epoch < %s",
                    (tenant_id, int(epoch)),
                )
        except Exception as exc:
            record_diagnostic("storage.semantic_cache", "skipped", exc)

    def _pg_store(self, tenant_id: str, query: str, entry: CacheEntry) -> None:
        """尽最大努力将新缓存条目同步至 PostgreSQL semantic_cache_entries 并清理过期行。"""
        if not self._pg_sync or len(entry.embedding) != 512:
            return
        try:
            from taozhi.infrastructure.persistence.database import as_jsonb, database_connection

            payload = {
                "answer": entry.answer,
                "citations": entry.citations,
                "sources": entry.sources,
                "input_level": entry.input_level,
                "redacted": entry.redacted,
                "entities": list(entry.entities),
                "fact_question_hex": entry.fact_question.hex(),
            }
            doc_ids = [
                str(s.get("document_id") or "") for s in entry.sources if s.get("document_id")
            ]
            with database_connection() as conn, conn.transaction():
                conn.execute(
                    "DELETE FROM semantic_cache_entries WHERE tenant_id=%s AND expires_at <= now()",
                    (tenant_id,),
                )
                conn.execute(
                    "INSERT INTO semantic_cache_entries("
                    "entry_id,tenant_id,acl_scope_hash,model_tag,tenant_epoch,hits,question_text,embedding,response_payload,doc_ids,expires_at"
                    ") VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now() + make_interval(secs => %s)) "
                    "ON CONFLICT (entry_id) DO NOTHING",
                    (
                        entry.id,
                        tenant_id,
                        entry.acl_scope_hash,
                        entry.model_tag,
                        entry.tenant_epoch,
                        entry.hits,
                        query,
                        entry.embedding,
                        as_jsonb(payload),
                        json.dumps(doc_ids, ensure_ascii=False),
                        self.ttl_seconds,
                    ),
                )
        except Exception as exc:
            record_diagnostic("storage.semantic_cache", "skipped", exc)

    def get(
        self,
        tenant_id: str,
        query: str,
        input_level: int = 1,
        boss: bool = False,
        epoch: int | None = None,
        *,
        acl_scope_hash: str = "",
        model_tag: str = "",
        exclude_ids: set[str] | None = None,
    ) -> dict[str, Any] | None:
        """检索语义缓存并严格校验租户、ACL 权限域、模型标签与密级范围。"""
        if not embedding_available():
            with self._lock:
                self._misses += 1
            return None

        t0 = time.monotonic()
        effective_tag = model_tag or model_signature()
        try:
            q_vec = encode_query(query)[0]
        except Exception as exc:
            record_diagnostic("retrieval.embedding", "skipped", exc)
            with self._lock:
                self._misses += 1
            return None

        with self._lock:
            epoch_changed, epoch_fresh = self._sync_epoch_unlocked(tenant_id, epoch)
            if not epoch_fresh:
                self._misses += 1
                return None
            generation_before = self._l1_generations.get(tenant_id, 0)
            entries_ref = self._entries.get(tenant_id, [])
            matrix = self._matrices.get(tenant_id)
            snapshot_entries = (
                list(entries_ref)
                if (entries_ref and matrix is not None and matrix.shape[1] == len(q_vec))
                else []
            )

        if epoch_changed and epoch is not None:
            self._pg_evict_stale_epoch(tenant_id, int(epoch))

        q_entities = _norm_entities(query)
        fact_question = _fact_question(query)
        matched_entry: CacheEntry | None = None
        best_sim = 0.0
        expired_ids: set[str] = set()
        pg_hit = False

        if snapshot_entries and matrix is not None:
            sims = np.dot(matrix[: len(snapshot_entries)], q_vec)
            candidates = [
                int(i) for i in np.argsort(-sims) if float(sims[i]) >= self.similarity_threshold
            ]
            now = time.monotonic()
            for idx in candidates:
                entry = snapshot_entries[idx]
                if now - entry.created_at > self.ttl_seconds:
                    expired_ids.add(entry.id)
                    continue
                if exclude_ids and entry.id in exclude_ids:
                    continue
                if entry.acl_scope_hash != acl_scope_hash or entry.model_tag != effective_tag:
                    continue
                if entry.input_level > input_level:
                    continue
                if entry.entities != q_entities or entry.fact_question != fact_question:
                    continue
                if boss and entry.redacted:
                    continue
                matched_entry = entry
                best_sim = float(sims[idx])
                break

        if matched_entry is None and self._pg_sync:
            for pg_entry in self._pg_lookup(
                tenant_id,
                q_vec,
                acl_scope_hash,
                effective_tag,
                epoch=epoch,
                exclude_ids=exclude_ids,
            ):
                if exclude_ids and pg_entry.id in exclude_ids:
                    continue
                if pg_entry.input_level > input_level:
                    continue
                if pg_entry.entities != q_entities or pg_entry.fact_question != fact_question:
                    continue
                if boss and pg_entry.redacted:
                    continue
                matched_entry = pg_entry
                best_sim = float(np.dot(pg_entry.embedding, q_vec))
                pg_hit = True
                break

        hit_payload: dict[str, Any] | None = None
        if expired_ids or matched_entry is not None:
            with self._lock:
                if expired_ids and tenant_id in self._entries:
                    kept = [e for e in self._entries[tenant_id] if e.id not in expired_ids]
                    if len(kept) != len(self._entries[tenant_id]):
                        self._entries[tenant_id] = kept
                        self._rebuild_matrix(tenant_id)
                if matched_entry is not None:
                    same_gen = self._l1_generations.get(tenant_id, 0) == generation_before
                    if pg_hit and same_gen:
                        self._insert_l1_unlocked(tenant_id, matched_entry)
                    matched_entry.hits += 1
                    self._hits += 1
                    answer = matched_entry.answer
                    citations = copy.deepcopy(matched_entry.citations)
                    sources_copy = copy.deepcopy(matched_entry.sources)
                    if not boss and not matched_entry.redacted:
                        answer = redact(answer)
                        citations = [
                            dict(c, quote=redact(c["quote"])) if c.get("quote") else c
                            for c in citations
                        ]
                    elapsed = (time.monotonic() - t0) * 1000
                    logger.info("语义缓存命中（相似度 %.4f，耗时 %.2f 毫秒）", best_sim, elapsed)
                    hit_payload = {
                        "entry_id": matched_entry.id,
                        "cache_hit": True,
                        "similarity": round(best_sim, 4),
                        "answer": answer,
                        "citations": citations,
                        "sources": sources_copy,
                        "latency_ms": round(elapsed, 2),
                    }
        if hit_payload is not None:
            if pg_hit:
                self._pg_touch_hit(tenant_id, hit_payload["entry_id"])
            return hit_payload

        with self._lock:
            self._misses += 1
        return None

    def put(
        self,
        tenant_id: str,
        query: str,
        answer: str,
        citations: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        input_level: int = 1,
        redacted: bool = False,
        epoch: int | None = None,
        *,
        acl_scope_hash: str = "",
        model_tag: str = "",
    ) -> bool:
        """将高质量权威答案与证据写入语义缓存（带权限域、模型标签与可选 PG 多副本同步）。"""
        if not sources or any(s.get("kind") != "document" for s in sources):
            return False
        if self.max_entries_per_tenant <= 0 or not answer.strip() or not embedding_available():
            return False

        effective_tag = model_tag or model_signature()
        try:
            q_vec = encode_query(query)[0]
        except Exception as exc:
            record_diagnostic("retrieval.embedding", "skipped", exc)
            return False

        entry = CacheEntry(
            id=f"sc_{uuid4().hex}",
            embedding=q_vec,
            answer=answer,
            citations=citations,
            sources=sources,
            input_level=input_level,
            created_at=time.monotonic(),
            redacted=redacted,
            entities=_norm_entities(query),
            fact_question=_fact_question(query),
            acl_scope_hash=acl_scope_hash,
            model_tag=effective_tag,
            tenant_epoch=int(epoch or 0),
        )

        with self._lock:
            epoch_changed, epoch_fresh = self._sync_epoch_unlocked(tenant_id, epoch)
            if not epoch_fresh:
                return False
            self._insert_l1_unlocked(tenant_id, entry)

        if epoch_changed and epoch is not None:
            self._pg_evict_stale_epoch(tenant_id, int(epoch))
        self._pg_store(tenant_id, query, entry)
        return True

    def _pg_invalidate(
        self,
        tenant_id: str,
        *,
        entry_id: str | None = None,
        document_id: str | None = None,
    ) -> None:
        """同步删除 PostgreSQL semantic_cache_entries 中已失效的条目。"""
        if not self._pg_sync or (not entry_id and not document_id):
            return
        try:
            from taozhi.infrastructure.persistence.database import database_connection

            with database_connection() as conn, conn.transaction():
                if entry_id:
                    conn.execute(
                        "DELETE FROM semantic_cache_entries WHERE tenant_id=%s AND entry_id=%s",
                        (tenant_id, entry_id),
                    )
                if document_id:
                    conn.execute(
                        "DELETE FROM semantic_cache_entries WHERE tenant_id=%s AND doc_ids @> %s::jsonb",
                        (tenant_id, json.dumps([document_id], ensure_ascii=False)),
                    )
        except Exception as exc:
            record_diagnostic("storage.semantic_cache", "skipped", exc)

    def _pg_clear(self, tenant_id: str | None = None) -> None:
        """同步清空 PostgreSQL semantic_cache_entries 中的缓存条目。"""
        if not self._pg_sync:
            return
        try:
            from taozhi.infrastructure.persistence.database import database_connection

            with database_connection() as conn, conn.transaction():
                if tenant_id:
                    conn.execute(
                        "DELETE FROM semantic_cache_entries WHERE tenant_id=%s",
                        (tenant_id,),
                    )
                else:
                    conn.execute("DELETE FROM semantic_cache_entries")
        except Exception as exc:
            record_diagnostic("storage.semantic_cache", "skipped", exc)

    def invalidate(
        self,
        tenant_id: str,
        entry_id: str | None = None,
        document_id: str | None = None,
    ) -> int:
        """按条目 ID 或来源文档 ID 精准淘汰失效缓存，避免阻塞后续合规条目。"""
        removed = 0
        with self._lock:
            entries = self._entries.get(tenant_id)
            if entries:
                before = len(entries)
                kept = []
                for entry in entries:
                    if entry_id and entry.id == entry_id:
                        continue
                    if document_id and any(
                        s.get("document_id") == document_id for s in (entry.sources or [])
                    ):
                        continue
                    kept.append(entry)
                removed = before - len(kept)
                if removed:
                    self._entries[tenant_id] = kept
                    self._rebuild_matrix(tenant_id)
        self._pg_invalidate(tenant_id, entry_id=entry_id, document_id=document_id)
        return removed

    def clear(self, tenant_id: str | None = None) -> None:
        """清空缓存（如知识库主版本（major）变更时调用）。"""
        with self._lock:
            if tenant_id:
                self._entries.pop(tenant_id, None)
                self._matrices.pop(tenant_id, None)
                self._tenant_epochs.pop(tenant_id, None)
            else:
                self._entries.clear()
                self._matrices.clear()
                self._tenant_epochs.clear()
        self._pg_clear(tenant_id)

    def stats(self) -> dict[str, Any]:
        """返回缓存统计监控指标。"""
        with self._lock:
            total = self._hits + self._misses
            hit_rate = (self._hits / total) if total > 0 else 0.0
            total_entries = sum(len(v) for v in self._entries.values())
            return {
                "hits": self._hits,
                "misses": self._misses,
                "total_requests": total,
                "hit_rate": round(hit_rate, 4),
                "total_cached_entries": total_entries,
                "pg_sync": self._pg_sync,
            }


_global_semantic_cache: SemanticCache | None = None
_cache_init_lock = threading.Lock()


def get_semantic_cache() -> SemanticCache:
    """获取语义缓存全局单例（启用 PG 多副本后台同步，写失败自动忽略）。"""
    global _global_semantic_cache
    if _global_semantic_cache is None:
        with _cache_init_lock:
            if _global_semantic_cache is None:
                _global_semantic_cache = SemanticCache(pg_sync=True)
    return _global_semantic_cache
