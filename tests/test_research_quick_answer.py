"""速答 Worker：原生工具调用，一次问答与研究路径回归。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from research_support import answer, scripted, tool_call

from taozhi.application.research.graph import execute_autonomous_agents


def _lead_quick_script():
    """构造 Lead 选择速答的脚本。"""
    return [tool_call("quick_answer", reason="简单问题，一次回答即可")]


def test_simple_question_uses_quick_answer_without_research_report(research_llm):
    """Supervisor 选择速答后，不经过研报合成，直接返回简洁答案。"""
    mock = MagicMock()
    mock.chat.return_value = ""
    scripted(
        mock,
        lead=_lead_quick_script(),
        quick=[answer("USB-C 是可正反插的接口标准。")],
    )
    with research_llm(mock):
        result = execute_autonomous_agents(keyword="USB-C", user_query="什么是 USB-C？")

    assert result["report"] == "USB-C 是可正反插的接口标准。"
    assert result["outline"] == []
    assert result["system_status"] == "COMPLETED"
    assert result["stop_reason"] == "completed"
    mock.chat.assert_not_called()
    assert len(result["subagents"]) == 1
    assert result["subagents"][0]["role"] == "research.quick_answer"
    assert result["evidence_pool"][0]["role"] == "research.quick_answer"
    assert any("速答专员" in context.system_prompt for context in mock.contexts)
    assert any({"search_web"} <= {tool.name for tool in context.tools} for context in mock.contexts)


def test_quick_answer_can_use_one_web_tool(research_llm):
    """速答 Worker 允许一次网页检索，并把结果作为证据回写。"""
    mock = MagicMock()
    mock.chat.return_value = ""
    scripted(
        mock,
        lead=_lead_quick_script(),
        quick=[
            tool_call("search_web", query="手机壳 主流价格"),
            answer("主流价格约 39.9 元。"),
        ],
    )
    with (
        research_llm(mock),
        patch(
            "taozhi.infrastructure.tools.search_web.search_web",
            return_value=[
                {
                    "title": "价格行情",
                    "snippet": "39.9 元",
                    "url": "https://example.com/a",
                    "source": "test",
                }
            ],
        ),
    ):
        result = execute_autonomous_agents(
            keyword="手机壳", user_query="手机壳目前主流价格是多少？"
        )

    tools = result["subagents"][0]["tools"]
    assert [tool["name"] for tool in tools] == ["search_web"]
    evidence = result["evidence_pool"][0]
    assert evidence["channel"] == "web"
    assert evidence["platform_items"]["web"][0]["url"] == "https://example.com/a"
    assert result["report"] == "主流价格约 39.9 元。"


def test_quick_answer_rejects_sourcing_tool_and_does_not_fabricate(research_llm):
    """速答 Worker 不得调用 1688/Amazon；越权时如实回答资料不足。"""
    mock = MagicMock()
    mock.chat.return_value = ""
    scripted(
        mock,
        lead=_lead_quick_script(),
        quick=[tool_call("search_1688", keyword="保温杯")],
    )
    with research_llm(mock):
        result = execute_autonomous_agents(keyword="保温杯", user_query="保温杯 全网口碑怎么样？")

    assert result["subagents"][0]["tools"] == []
    assert result["evidence_pool"][0]["status"] == "error"
    assert "没有足够" in result["report"]
    mock.chat.assert_not_called()


def test_quick_answer_empty_tool_result_is_reported_as_gap(research_llm):
    """工具空结果时速答回答必须说明缺失，不生成虚假数字。"""
    mock = MagicMock()
    mock.chat.return_value = ""
    scripted(
        mock,
        lead=_lead_quick_script(),
        quick=[
            tool_call("search_web", query="冷门配件 价格"),
            answer(""),
        ],
    )
    with (
        research_llm(mock),
        patch("taozhi.infrastructure.tools.search_web.search_web", return_value=[]),
    ):
        result = execute_autonomous_agents(keyword="冷门配件", user_query="冷门配件多少钱？")

    assert result["evidence_pool"][0]["status"] in ("empty", "error")
    assert "没有足够" in result["report"]
    assert result["evidence_pool"][0]["gaps_or_errors"]
