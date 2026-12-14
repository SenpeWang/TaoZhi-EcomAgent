"""长期记忆库读写、隔离与降级契约。"""

from __future__ import annotations

import pytest

from taozhi.application.memory.recall import recall_long_term
from taozhi.infrastructure.memory.service import get_memory_store, reset_memory_stores
from taozhi.infrastructure.memory.store import LongTermMemoryStore


def test_remember_and_recall_fact_with_source_refs(tmp_path):
    """写入事实带证据引用，召回按关键词返回且保留引用。"""
    store = LongTermMemoryStore(storage_dir=tmp_path, tenant_id="tenant_a")
    store.remember_fact(
        "保温杯", "出厂价", "12元", confidence=0.9, source="research", source_refs=["ev_1", "ev_2"]
    )
    facts = store.recall_facts(query="保温杯", limit=5, min_confidence=0.5, half_life_days=30)
    assert len(facts) == 1
    assert facts[0]["source_refs"] == ["ev_1", "ev_2"]
    assert facts[0]["object"] == "12元"


def test_tenant_directories_are_isolated(tmp_path):
    """不同租户写入不同目录，互不可见。"""
    first = LongTermMemoryStore(storage_dir=tmp_path, tenant_id="tenant_a")
    second = LongTermMemoryStore(storage_dir=tmp_path, tenant_id="tenant_b")
    first.remember_fact("保温杯", "出厂价", "12元")
    assert second.recall_facts(query="保温杯", limit=5, min_confidence=0.0, half_life_days=30) == []


def test_rules_are_idempotent_and_filterable(tmp_path):
    """同文本规则重复写入返回同一条目，可按类别召回。"""
    store = LongTermMemoryStore(storage_dir=tmp_path, tenant_id="tenant_a")
    first = store.remember_rule(text="使用人民币", category="style")
    again = store.remember_rule(text="使用人民币", category="style")
    store.remember_rule(text="禁止夸大宣传", category="constraint")
    assert first["id"] == again["id"]
    assert [item["text"] for item in store.recall_rules(category="style", limit=5)] == [
        "使用人民币"
    ]
    assert len(store.recall_rules(category=None, limit=5)) == 2


def test_corrupt_memory_file_raises_and_recall_degrades(tmp_path):
    """文件损坏时写入显式失败，召回包装降级为空列表。"""
    store = LongTermMemoryStore(storage_dir=tmp_path, tenant_id="tenant_a")
    store.facts_file.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        store.remember_fact("保温杯", "出厂价", "12元")
    assert (
        recall_long_term(
            store=store, query="保温杯", limit=5, min_confidence=0.0, half_life_days=30
        )
        == []
    )


def test_reset_memory_stores_drops_cached_instances():
    """重置后按当前目录重建租户记忆库实例。"""
    reset_memory_stores()
    first = get_memory_store("default")
    reset_memory_stores()
    second = get_memory_store("default")
    assert first is not second
    reset_memory_stores()
