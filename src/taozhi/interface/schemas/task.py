"""智能问答与工具调用请求模型。"""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from taozhi.interface.schemas.common import Input


class Question(Input):
    """智能问答任务提交请求体；调研任务统一走 /api/research 接口。"""

    question: str = Field(min_length=1, max_length=4000)
    kind: Literal["ask"] = "ask"
    node_id: str = ""
    input_level: int = Field(default=1, ge=1, le=3)
    conversation_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    require_review: bool = False
    allow_external: bool = True
    allow_public_reference: bool = True
    allow_general_knowledge: bool = False
    sku_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    order_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")


class Tool(Input):
    """直接受控工具调用请求体。"""

    name: Literal["search_knowledge", "query_stock", "query_order"]
    query: str = Field(default="", max_length=4000)
    identifier: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")

    @model_validator(mode="after")
    def require_operand(self) -> "Tool":
        """按工具类型校验必填的操作数。"""
        if self.name == "search_knowledge" and not self.query.strip():
            raise ValueError("search_knowledge 需要非空 query")
        if self.name in ("query_stock", "query_order") and not self.identifier:
            raise ValueError("库存与订单查询需要非空 identifier")
        return self
