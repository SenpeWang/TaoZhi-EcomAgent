"""遥测接口：应用层通过可配置后端记录诊断/跨度，不直接依赖 observability 包。"""

from __future__ import annotations

from typing import Any

_modules: tuple[Any, ...] = ()


def configure_telemetry(*modules: Any) -> None:
    """由组合根注入观测后端模块。"""
    global _modules
    _modules = modules


def __getattr__(name: str) -> Any:
    """从已注入的观测模块中解析函数。"""
    for module in _modules:
        if hasattr(module, name):
            return getattr(module, name)
    raise AttributeError(f"telemetry 未提供 {name}；请检查组合根配置")
