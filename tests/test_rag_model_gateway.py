"""RAG ModelGateway 的 AI Models 适配测试。"""

from __future__ import annotations

from taozhi.domain.ai.types import AssistantMessage, Model
from taozhi.infrastructure.rag.adapters import LLMModelGateway


class _Models:
    """返回固定 AssistantMessage 的 Models 桩。"""

    def __init__(self, content: str):
        self.content = content
        self.calls = []

    def get_model(self, provider_id: str, model_id: str):
        """返回默认模型。"""
        return Model(
            id="default",
            name="default",
            provider="taozhi",
            api="openai-completions",
            base_url="",
            context_window=8192,
            max_tokens=1024,
        )

    def complete(self, model, context):
        """记录上下文并返回固定结果。"""
        self.calls.append(context)
        return AssistantMessage(content=self.content)


def test_gateway_chat_uses_models_context() -> None:
    """chat 把 system 与消息转成 AI Context。"""
    models = _Models("回答")
    gateway = LLMModelGateway(models=models)
    assert gateway.chat([{"role": "user", "content": "问题"}], system="系统") == "回答"
    assert models.calls[0].system_prompt == "系统"


def test_gateway_chat_json_parses_json() -> None:
    """chat_json 解析模型 JSON 并返回对象。"""
    models = _Models('{"answer":"ok"}')
    gateway = LLMModelGateway(models=models)
    assert gateway.chat_json([{"role": "user", "content": "问题"}], schema=None) == {"answer": "ok"}
