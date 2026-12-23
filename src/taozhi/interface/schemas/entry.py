"""跨入口统一网关 HTTP 请求模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class EntryMessageInput(BaseModel):
    """统一入口消息提交体：支持全路由自动分流或锁定具体业务通道。"""

    input: str = Field(min_length=1, max_length=4000, description="用户原始提问或指令")
    conversation_id: str = Field(default="", max_length=128, description="可选会话标识")
    node_id: str = Field(default="", max_length=128, description="可选组织节点标识")
    channel: Literal["auto", "rag", "bi", "research"] = Field(
        default="auto",
        description="通道模式：auto 自动分流，或锁定 rag / bi / research",
    )
    allow_external: bool = Field(default=True, description="是否允许在策略允许时使用外部模型")
    require_review: bool = Field(default=False, description="是否要求人工审核")
    request_id: str = Field(default="", max_length=128, description="可选客户端幂等标识")
