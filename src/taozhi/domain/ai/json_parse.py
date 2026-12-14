"""模型文本中的 JSON 提取与 Pydantic Schema 校验工具（Domain Layer，纯标准库实现）。"""

from __future__ import annotations

import json
from typing import Any


def _decode_first_json(text: str) -> Any:
    """容错提取首个完整 JSON 对象或数组，兼容前后缀说明文字与代码块围栏。"""
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0].strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(cleaned):
            if ch in "{[":
                try:
                    obj, _ = decoder.raw_decode(cleaned[idx:])
                    return obj
                except json.JSONDecodeError:
                    continue
        raise


def parse_model_json(raw: str, schema: Any) -> Any:
    """清洗代码块围栏并提取合法 JSON，传入 Pydantic 模型时同步校验。"""
    data = _decode_first_json(raw)
    if schema is not None and hasattr(schema, "model_validate"):
        return schema.model_validate(data)
    return data
