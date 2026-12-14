"""按租户存储长期事实与规则，通过文件锁串行化并发更新。"""

from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from taozhi.config import PROJECT_ROOT, resolve_setting
from taozhi.domain.memory import rank_facts
from taozhi.infrastructure.observability.tracing import record_diagnostic

_LOG = logging.getLogger(__name__)


@contextmanager
def _write_lock(path: Path) -> Iterator[None]:
    """读、改、替换共用一把稳定的文件锁，关闭描述符时释放。"""
    with path.with_suffix(".lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _read_entries(path: Path) -> list[dict]:
    """从已原子发布的版本读取记录；损坏的文件保留给运行日志诊断。"""
    with path.open(encoding="utf-8") as stream:
        entries = json.load(stream)
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("调研记忆文件格式无效")
    return entries


def _write_entries(path: Path, entries: list[dict]) -> None:
    """在同一目录完成序列化后替换旧版本，失败时清理未发布文件。"""
    descriptor, name = tempfile.mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(entries, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _next_id(prefix: str, entries: list[dict]) -> str:
    """为已有版本保留原编号，并避开历史记录中可能存在的非连续编号。"""
    used = {str(entry.get("id")) for entry in entries}
    number = len(entries) + 1
    while f"{prefix}_{number}" in used:
        number += 1
    return f"{prefix}_{number}"


class LongTermMemoryStore:
    """持久化长期记忆仓库，管理租户级规则、偏好设定与电商知识事实（支持多副本 PostgreSQL 与本地文件原子锁）。"""

    def __init__(
        self,
        storage_dir: Path | None = None,
        tenant_id: str = "default",
        *,
        use_postgres: bool | None = None,
    ) -> None:
        """初始化指定租户的持久化记忆库。

        Args:
            storage_dir: 自定义存储根路径；传入时强制走本地文件锁存储。
            tenant_id: 租户标识符，实现物理数据隔离。
            use_postgres: 显式开关 PostgreSQL 多副本同步；None 时在无本地路径覆盖的生产/常规模式下启用。
        """
        self.tenant_id = str(tenant_id).strip() or "default"
        if self.tenant_id in {".", ".."} or Path(self.tenant_id).name != self.tenant_id:
            raise ValueError("租户标识必须为单个目录名")
        base_dir_override = str(resolve_setting("memory_dir", "ECOM_MEMORY_DIR") or "").strip()
        if base_dir_override:
            default_base = Path(base_dir_override)
        else:
            default_base = PROJECT_ROOT / "data/runtime/memory"
        base_dir = Path(storage_dir) if storage_dir is not None else default_base
        self.storage_dir = base_dir / self.tenant_id
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._use_pg = (
            bool(use_postgres)
            if use_postgres is not None
            else (storage_dir is None and not base_dir_override)
        )

        self.rules_file = self.storage_dir / "learned_rules.json"
        self.facts_file = self.storage_dir / "entity_facts.json"

        for path in (self.rules_file, self.facts_file):
            if not path.exists():
                with _write_lock(path):
                    if not path.exists():
                        _write_entries(path, [])

    def _pg_remember_rule(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """在启用 PG 多副本模式时将规则幂等写入 long_term_memory_rules；失败静默回落文件。"""
        if not self._use_pg:
            return None
        try:
            from taozhi.infrastructure.persistence.database import database_connection, fetch_one

            rule_id = (
                "rule_"
                + hashlib.sha256(f"{self.tenant_id}|{entry['text']}".encode()).hexdigest()[:20]
            )
            with database_connection() as conn, conn.transaction():
                row = fetch_one(
                    conn,
                    "INSERT INTO long_term_memory_rules(id,tenant_id,topic,content,evidence_excerpt,source_run_id) "
                    "VALUES(%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET topic=EXCLUDED.topic, updated_at=now() "
                    "WHERE long_term_memory_rules.tenant_id = EXCLUDED.tenant_id "
                    "RETURNING id,tenant_id,topic,content,evidence_excerpt,source_run_id,created_at",
                    (
                        rule_id,
                        self.tenant_id,
                        entry["category"],
                        entry["text"],
                        entry["source"],
                        "",
                    ),
                )
            if row:
                return {
                    "id": str(row["id"]),
                    "tenant_id": self.tenant_id,
                    "text": str(row["content"]),
                    "category": str(row["topic"]),
                    "source": str(row["evidence_excerpt"]),
                    "confidence": entry["confidence"],
                    "learned_at": row["created_at"].isoformat()
                    if row.get("created_at")
                    else entry["learned_at"],
                }
        except Exception as exc:
            record_diagnostic("storage.memory", "fallback", exc)
            return None
        return None

    def _pg_recall_rules(self, *, category: str | None, limit: int) -> list[dict[str, Any]] | None:
        """从 PostgreSQL long_term_memory_rules 读取租户规则，不可用时返回 None 回落文件。"""
        if not self._use_pg:
            return None
        try:
            from taozhi.infrastructure.persistence.database import database_connection, fetch_all

            with database_connection() as conn:
                if category:
                    rows = fetch_all(
                        conn,
                        "SELECT id,tenant_id,topic,content,evidence_excerpt,created_at FROM long_term_memory_rules "
                        "WHERE tenant_id=%s AND topic=%s ORDER BY created_at DESC LIMIT %s",
                        (self.tenant_id, category, max(0, int(limit))),
                    )
                else:
                    rows = fetch_all(
                        conn,
                        "SELECT id,tenant_id,topic,content,evidence_excerpt,created_at FROM long_term_memory_rules "
                        "WHERE tenant_id=%s ORDER BY created_at DESC LIMIT %s",
                        (self.tenant_id, max(0, int(limit))),
                    )
            return [
                {
                    "id": str(r["id"]),
                    "tenant_id": self.tenant_id,
                    "text": str(r["content"]),
                    "category": str(r["topic"]),
                    "source": str(r["evidence_excerpt"]),
                    "confidence": 1.0,
                    "learned_at": r["created_at"].isoformat() if r.get("created_at") else "",
                }
                for r in rows
            ]
        except Exception as exc:
            record_diagnostic("storage.memory", "fallback", exc)
            return None

    def _pg_remember_fact(self, entry: dict[str, Any], *, allow_overwrite: bool) -> None:
        """在启用 PG 多副本模式时同步写入 long_term_memory_facts（失败不影响本地提交）。"""
        if not self._use_pg:
            return
        try:
            from taozhi.infrastructure.persistence.database import database_connection

            raw_key = (
                f"{self.tenant_id}|{entry['subject']}|{entry['predicate']}"
                if allow_overwrite
                else f"{self.tenant_id}|{entry['id']}"
            )
            fact_id = "fact_" + hashlib.sha256(raw_key.encode()).hexdigest()[:20]
            payload = json.dumps(
                {
                    "value": entry["object"],
                    "source": entry["source"],
                    "source_refs": entry["source_refs"],
                },
                ensure_ascii=False,
            )
            with database_connection() as conn, conn.transaction():
                conn.execute(
                    "INSERT INTO long_term_memory_facts(id,tenant_id,subject,attribute,value,source_url,confidence) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET value=EXCLUDED.value,source_url=EXCLUDED.source_url,"
                    "confidence=EXCLUDED.confidence,verified_at=now(),updated_at=now() "
                    "WHERE long_term_memory_facts.tenant_id = EXCLUDED.tenant_id",
                    (
                        fact_id,
                        self.tenant_id,
                        entry["subject"],
                        entry["predicate"],
                        payload,
                        entry["source"],
                        float(entry["confidence"]),
                    ),
                )
        except Exception as exc:
            record_diagnostic("storage.memory", "fallback", exc)

    def _pg_recall_facts(self) -> list[dict[str, Any]] | None:
        """从 PostgreSQL long_term_memory_facts 加载全租户事实供 rank_facts 排序；不可用时回落文件。"""
        if not self._use_pg:
            return None
        try:
            from taozhi.infrastructure.persistence.database import database_connection, fetch_all

            with database_connection() as conn:
                rows = fetch_all(
                    conn,
                    "SELECT id,subject,attribute,value,source_url,confidence,updated_at "
                    "FROM long_term_memory_facts WHERE tenant_id=%s ORDER BY updated_at DESC LIMIT 500",
                    (self.tenant_id,),
                )
            out: list[dict[str, Any]] = []
            for r in rows:
                raw_val = str(r.get("value") or "")
                obj_val: Any = raw_val
                source = str(r.get("source_url") or "agent_discovery")
                source_refs: list[str] = []
                if raw_val.startswith("{"):
                    try:
                        parsed = json.loads(raw_val)
                        obj_val = parsed.get("value", raw_val)
                        source = str(parsed.get("source") or source)
                        source_refs = list(parsed.get("source_refs") or [])
                    except Exception as exc:
                        _LOG.warning("解析长期记忆事实载荷失败 (%s): %s", r.get("id"), exc)
                out.append(
                    {
                        "id": str(r["id"]),
                        "tenant_id": self.tenant_id,
                        "subject": str(r["subject"]),
                        "predicate": str(r["attribute"]),
                        "object": obj_val,
                        "confidence": float(r.get("confidence") or 0.8),
                        "source": source,
                        "source_refs": source_refs,
                        "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else "",
                    }
                )
            return out
        except Exception as exc:
            record_diagnostic("storage.memory", "fallback", exc)
            return None

    def remember_rule(
        self,
        text: str,
        category: str = "general",
        source: str = "user_instruction",
        confidence: float = 1.0,
    ) -> dict[str, Any]:
        """沉淀一条持久化学习规则。"""
        rule_text = text.strip()
        with _write_lock(self.rules_file):
            rules = _read_entries(self.rules_file)
            for rule in rules:
                if rule.get("text") == rule_text:
                    self._pg_remember_rule(rule)
                    return rule
            entry = {
                "id": _next_id("rule", rules),
                "tenant_id": self.tenant_id,
                "text": rule_text,
                "category": category,
                "source": source,
                "confidence": confidence,
                "learned_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            rules.append(entry)
            _write_entries(self.rules_file, rules)
        pg_entry = self._pg_remember_rule(entry)
        return pg_entry or entry

    def recall_rules(self, *, category: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        """按类别与时间倒序返回租户规则。"""
        pg_items = self._pg_recall_rules(category=category, limit=limit)
        if pg_items is not None:
            return pg_items
        items = _read_entries(self.rules_file)
        if category:
            items = [item for item in items if item.get("category") == category]
        items.sort(key=lambda item: str(item.get("learned_at") or ""), reverse=True)
        return items[: max(0, int(limit))]

    def remember_fact(
        self,
        subject: str,
        predicate: str,
        object_val: Any,
        confidence: float = 1.0,
        source: str = "agent_discovery",
        allow_overwrite: bool = True,
        source_refs: Sequence[str] = (),
    ) -> dict[str, Any]:
        """记录一条实体知识三元组事实。"""
        subject, predicate = subject.strip(), predicate.strip()
        refs = [str(item) for item in source_refs if item]
        with _write_lock(self.facts_file):
            facts = _read_entries(self.facts_file)
            entry = next(
                (
                    fact
                    for fact in facts
                    if allow_overwrite
                    and fact.get("subject") == subject
                    and fact.get("predicate") == predicate
                ),
                None,
            )
            if entry is None:
                entry = {
                    "id": _next_id("fact", facts),
                    "tenant_id": self.tenant_id,
                    "subject": subject,
                    "predicate": predicate,
                }
                facts.append(entry)
            entry.update(
                object=object_val,
                confidence=confidence,
                source=source,
                source_refs=refs,
                updated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
            _write_entries(self.facts_file, facts)
        self._pg_remember_fact(entry, allow_overwrite=allow_overwrite)
        return entry

    def recall_facts(
        self,
        *,
        query: str,
        limit: int,
        min_confidence: float,
        half_life_days: float,
    ) -> list[dict[str, Any]]:
        """按相关度、置信度与时效召回租户事实。"""
        pg_entries = self._pg_recall_facts()
        entries = pg_entries if pg_entries is not None else _read_entries(self.facts_file)
        return rank_facts(
            entries,
            query=query,
            now=datetime.datetime.now(datetime.timezone.utc),
            half_life_days=half_life_days,
            min_confidence=min_confidence,
            limit=limit,
        )
