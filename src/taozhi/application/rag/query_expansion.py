"""按问答外发许可和调用预算生成 HyDE 检索向量。"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from taozhi.application.rag.prompts import RAG_PROMPTS
from taozhi.domain.interfaces.model import ModelError
from taozhi.domain.interfaces.rag import RagPorts

if TYPE_CHECKING:
    import numpy as np


class HydePassage(BaseModel):
    """HyDE 生成的假设性正文。"""

    text: str = Field(min_length=20)

    @field_validator("text")
    @classmethod
    def _strip(cls, value: str) -> str:
        """去除首尾空白并拒绝空正文。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("HyDE 正文为空")
        return cleaned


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
        raw_text = ports.model.chat(
            [{"role": "user", "content": redact(query)}],
            tier="fast", system=system or "", max_tokens=ports.hyde.max_tokens,
        )
        try:
            passage = HydePassage(text=raw_text)
        except ValidationError:
            trace.update(used=False, elapsed_ms=int((time.perf_counter() - started) * 1000),
                         llm_attempts=1, outcome="short_or_empty")
            return None
        trace.update(used=True, elapsed_ms=int((time.perf_counter() - started) * 1000),
                     llm_attempts=1, outcome="ok")
        return ports.embeddings.encode([passage.text[:ports.hyde.passage_chars]])[0]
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
