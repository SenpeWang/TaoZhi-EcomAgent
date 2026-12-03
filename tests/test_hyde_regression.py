"""HyDE 回归：缺失 Prompt 目录时不得静默降级为空向量。"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from taozhi.application.rag import query_expansion


class _FakeClient:
    """最小 LLM 客户端桩。"""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def chat(self, *args, **kwargs):
        """返回假设性正文。"""
        return "这是一段用于检索的假设性商品资料正文，包含型号与参数。"

    def close(self):
        """释放客户端桩。"""
        return None


class _FakeUsage:
    """最小 usage 上下文桩。"""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def to_dict(self):
        """返回 usage 字典。"""
        return {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2,
                "cost_usd": 0.0, "llm_attempts": 1, "failovers": 0}


def test_hyde_returns_vector_when_prompt_available(monkeypatch):
    """Prompt 目录存在时应正常生成 HyDE 向量，而不是被 NameError 吞掉。"""
    monkeypatch.setattr(query_expansion, "record_diagnostic",
                        lambda *args, **kwargs: print("DIAG", args, kwargs))
    monkeypatch.setattr(query_expansion, "load_config", lambda: SimpleNamespace(
        hyde_enabled=True, max_model_calls=8, hyde_max_tokens=64, hyde_passage_chars=200))
    monkeypatch.setattr("taozhi.ai.client.LLMClient", _FakeClient)
    monkeypatch.setattr("taozhi.ai.observability.usage_scope", lambda: _FakeUsage())
    monkeypatch.setattr("taozhi.infrastructure.knowledge.embedding.available", lambda: True)
    monkeypatch.setattr("taozhi.infrastructure.knowledge.embedding.encode_passages",
                        lambda texts: [[0.1, 0.2, 0.3]])
    vector = query_expansion.build_hyde_vector("LX-21 支持多少瓦？")
    assert vector == [0.1, 0.2, 0.3]