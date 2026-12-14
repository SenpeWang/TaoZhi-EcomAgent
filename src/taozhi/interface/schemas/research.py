"""调研 Host 接口 DTO：消息输入与会话创建。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ResearchMessageInput(BaseModel):
    """用户调研消息输入。"""

    input: str = Field(min_length=1, max_length=20000, description="用户原始诉求或追问")
    request_id: str = Field(default="", max_length=128, description="幂等请求编号")


class ResearchConversationInput(BaseModel):
    """新建调研会话输入。"""

    title: str = Field(default="", max_length=120, description="会话标题（可选）")
