"""按问答外发许可和调用预算生成 HyDE 检索向量。"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from taozhi.application.rag.prompts import RAG_PROMPTS
from taozhi.domain.interfaces.model import ModelError
from taozhi.domain.interfaces.rag import RagPorts

if TYPE_CHECKING:
    import numpy as np


def build_hyde_vector(
    query: str,
    *,
    ports: RagPorts,
    allowed: bool,
    trace_out: dict[str, Any] | None = None,
) -> np.ndarray | None:
    """脱敏后生成假设性答案并编码为检索向量。"""
    trace: dict[str, Any] = {
        "used": False,
        "elapsed_ms": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "llm_attempts": 0,
        "failovers": 0,
        "outcome": "skipped",
    }
    try:
        if not allowed:
            return None
        if not ports.hyde.enabled:
            return None
        from taozhi.domain.privacy import redact

        started = time.perf_counter()
        system, _ = RAG_PROMPTS.render("rag.hyde", {})
        text = ports.model.chat(
            [{"role": "user", "content": redact(query)}],
            tier="fast", system=system or "", max_tokens=ports.hyde.max_tokens,
        )
        trace.update(used=bool(text.strip()), elapsed_ms=int((time.perf_counter() - started) * 1000),
                     llm_attempts=1, outcome="ok" if text.strip() else "short_or_empty")
        if not text or len(text.strip()) < 20:
            return None
        return ports.embeddings.encode([text.strip()[:ports.hyde.passage_chars]])[0]
    except ModelError as exc:
        trace["outcome"] = "failed"
        ports.trace.event("retrieval.hyde", "skipped", exc)
        return None
    except Exception as exc:
        ports.trace.event("retrieval.hyde", "skipped", exc)
        return None
    finally:
        if trace_out is not None:
            trace_out.update(trace)
