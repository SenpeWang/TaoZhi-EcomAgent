"""MCP 工具参数契约：按 JSON Schema 补齐默认值并校验调用参数。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_TYPE_CHECKS = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: type(value) is int,
    "number": lambda value: type(value) in (int, float),
    "boolean": lambda value: type(value) is bool,
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
}


def required_names(schema: Mapping[str, Any]) -> set[str]:
    """返回 schema 声明的必填属性名。"""
    return set(schema.get("required") or ())


def apply_defaults(
    schema: Mapping[str, Any], arguments: Mapping[str, Any] | None
) -> dict[str, Any]:
    """按 schema 的 ``default`` 补齐缺省参数，返回新字典。"""
    result = dict(arguments or {})
    for name, spec in (schema.get("properties") or {}).items():
        if name not in result and isinstance(spec, dict) and "default" in spec:
            result[name] = spec["default"]
    return result


def validate_arguments(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
    """校验必填、额外字段、类型、枚举、正则、容器与数值/长度边界。"""
    properties = schema.get("properties") or {}
    actual = dict(arguments or {})
    if schema.get("additionalProperties", False) is False:
        unknown = sorted(set(actual) - set(properties))
        if unknown:
            raise ValueError(f"存在未声明的参数: {', '.join(unknown)}")
    missing = sorted(required_names(schema) - set(actual))
    if missing:
        raise ValueError(f"缺少必填参数: {', '.join(missing)}")
    for name, value in actual.items():
        _validate_value(name, properties.get(name) or {}, value)


def _matches_type(expected: Any, value: Any) -> bool:
    """判断值是否符合单类型或联合类型声明。"""
    if isinstance(expected, list):
        return any(_matches_type(item, value) for item in expected)
    if expected == "null":
        return value is None
    checker = _TYPE_CHECKS.get(expected)
    return True if checker is None else checker(value)


def _validate_value(name: str, spec: Mapping[str, Any], value: Any) -> None:
    """校验单个属性值；覆盖基本类型、联合类型、null 与数值/字符串边界。"""
    if "anyOf" in spec and isinstance(spec["anyOf"], list):
        if any(_is_valid_branch(branch, value) for branch in spec["anyOf"]):
            return
        raise ValueError(f"参数 {name} 类型或取值不符合要求")
    expected = spec.get("type")
    if expected is not None and not _matches_type(expected, value):
        raise ValueError(f"参数 {name} 类型不正确（期望 {expected}）")
    if value is None:
        return
    if "enum" in spec and value not in spec["enum"]:
        allowed = ", ".join(str(item) for item in spec["enum"])
        raise ValueError(f"参数 {name} 不在允许范围（允许：{allowed}）")
    if isinstance(value, (int, float)) and type(value) is not bool:
        if "minimum" in spec and value < spec["minimum"]:
            raise ValueError(f"参数 {name} 小于最小值 {spec['minimum']}")
        if "exclusiveMinimum" in spec and value <= spec["exclusiveMinimum"]:
            raise ValueError(f"参数 {name} 必须大于 {spec['exclusiveMinimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise ValueError(f"参数 {name} 大于最大值 {spec['maximum']}")
    if isinstance(value, str):
        if "minLength" in spec:
            min_len = int(spec["minLength"])
            if len(value) < min_len or (min_len >= 1 and len(value.strip()) < min_len):
                raise ValueError(f"参数 {name} 不能为空白且长度不能少于 {min_len}")
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            raise ValueError(f"参数 {name} 超过最大长度 {spec['maxLength']}")
        if "pattern" in spec and not re.search(str(spec["pattern"]), value):
            raise ValueError(f"参数 {name} 格式不符合要求")


def _is_valid_branch(branch: Mapping[str, Any], value: Any) -> bool:
    """辅助校验 anyOf 联合分支。"""
    try:
        _validate_value("_branch", branch, value)
        return True
    except ValueError:
        return False
