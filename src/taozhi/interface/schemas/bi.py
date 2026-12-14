"""指标智能问数请求契约。"""

from __future__ import annotations

from pydantic import Field

from taozhi.interface.schemas.common import Input


class BiQueryInput(Input):
    """指标智能问数提交请求体；与知识问答 /api/tasks 物理隔离。"""

    question: str = Field(min_length=1, max_length=4000)
    node_id: str = ""
    require_review: bool = False
