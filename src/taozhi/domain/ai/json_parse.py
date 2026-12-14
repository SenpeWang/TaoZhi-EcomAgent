"""模型文本中的 JSON 提取与 Pydantic Schema 校验工具（Domain Layer，纯标准库实现）。"""

from __future__ import annotations

import json
from typing import Any


def _strip_fence(text: str) -> str:
    """移除模型输出首尾的 Markdown 代码块围栏。"""
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0].strip()
    return cleaned


def _validate_candidate(data: Any, schema: Any) -> Any:
    """按 Pydantic 模型校验已解析 JSON；未传模型时原样返回。"""
    if schema is not None and hasattr(schema, "model_validate"):
        return schema.model_validate(data)
    return data


def _decode_first_json(text: str, schema: Any = None) -> Any:
    """零拷贝提取首个满足 Schema 校验的完整 JSON 对象或数组。"""
    cleaned = _strip_fence(text)
    try:
        return _validate_candidate(json.loads(cleaned), schema)
    except Exception as first_exc:
        decoder = json.JSONDecoder()
        last_exc: Exception = first_exc
        for idx, ch in enumerate(cleaned):
            if ch not in "{[":
                continue
            try:
                obj, _ = decoder.raw_decode(cleaned, idx)
                return _validate_candidate(obj, schema)
            except Exception as exc:
                last_exc = exc
                continue
        raise last_exc


def parse_model_json(raw: str, schema: Any) -> Any:
    """清洗代码块围栏并提取合法 JSON，传入 Pydantic 模型时同步校验。"""
    return _decode_first_json(raw, schema=schema)
