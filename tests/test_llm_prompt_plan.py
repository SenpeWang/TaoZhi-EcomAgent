"""LLM PromptPlan 适配的消息顺序与静态 schema 测试。"""
from __future__ import annotations

from types import SimpleNamespace

from taozhi.domain.prompt_harness import build_prompt_plan
from taozhi.infrastructure.llm.client import LLMClient


def _client(captured: dict) -> LLMClient:
    """构造绕过网络初始化的 LLMClient，仅用于捕获 chat 参数。"""
    client = object.__new__(LLMClient)
    client.settings = SimpleNamespace(llm_output_cap=8192, llm_max_tokens=2048)
    def fake_chat(prompt, **kwargs):
        """记录 prompt/system 并返回可解析 JSON。"""
        captured.setdefault("calls", []).append({"prompt": prompt, **kwargs})
        return '{"ok": true}'
    client.chat = fake_chat
    return client


def test_chat_json_keeps_schema_rules_in_system() -> None:
    """schema/JSON 规则必须在静态 system，动态 prompt 保持原样。"""
    captured = {}
    client = _client(captured)
    client.chat_json("动态问题", schema=None, system="静态角色", retries=1)
    call = captured["calls"][0]
    assert call["prompt"] == "动态问题"
    assert "静态角色" in call["system"]
    assert "输出格式要求" in call["system"]
    assert "输出格式要求" not in call["prompt"]


def test_generate_uses_prompt_plan_prefix() -> None:
    """generate 把工具和 schema 放在 system 前缀，user 只保留动态尾部。"""
    captured = {}
    client = _client(captured)
    plan = build_prompt_plan(
        system="静态系统",
        tools=(),
        schema_text='{"type":"object"}',
        user="动态 user",
    )
    client.generate(plan, schema=None)
    call = captured["calls"][0]
    assert call["prompt"] == "动态 user"
    assert "静态系统" in call["system"]
    assert "动态 user" not in call["system"]