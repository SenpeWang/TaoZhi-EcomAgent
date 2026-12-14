"""测试多智能体上下文隔离、网络搜索工具与端到端原生工具调用调研系统。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from research_support import scripted, tool_call

from taozhi.application.agent.protocol import WorkspaceMode
from taozhi.application.agent.workspace import AgentWorkspace
from taozhi.application.research.graph import execute_autonomous_agents
from taozhi.infrastructure.tools.search_web import search_web


def test_subagent_workspace_isolation(tmp_path):
    """测试智能体隔离目录、scratch 暂存与 artifacts 交付。"""
    ctx = AgentWorkspace(
        conversation_id="test_sub_001",
        role="测试专员",
        workspace_mode=WorkspaceMode.BRANCH,
        root_dir=tmp_path,
    )

    assert ctx.scratch_dir.exists()
    assert ctx.artifacts_dir.exists()

    p1 = ctx.write_scratch("raw_data.json", '{"items": [1, 2, 3]}')
    assert p1.exists()
    assert str(p1) in ctx.get_scratch_files()

    p2 = ctx.write_artifact("report.md", "# 交付报告")
    assert p2.exists()
    assert str(p2) in ctx.get_artifacts()

    ctx.cleanup()
    assert not ctx.scratch_dir.exists()
    assert ctx.artifacts_dir.exists()


def test_search_web_tool():
    """测试网络搜索工具具备优雅降级与数据解析。"""
    fake_html = """
    <div class="result results_links results_links_deep web-result">
      <a class="result__a" href="https://example.com/item1">苹果16磁吸手机壳深度测评</a>
      <a class="result__url" href="https://example.com/item1">example.com/item1</a>
      <a class="result__snippet">2026年最新款式，超强吸力与磨砂质感防滑设计。</a>
    </div>
    """
    with (
        patch("taozhi.infrastructure.tools.search_web.search_web_via_mcp", return_value=[]),
        patch("taozhi.infrastructure.tools.search_web.search_bing_html", return_value=[]),
        patch("httpx.Client.post") as mock_post,
    ):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = fake_html
        mock_post.return_value = mock_resp

        results = search_web("手机壳", limit=5)
        assert len(results) == 1
        assert "苹果16磁吸手机壳深度测评" in results[0]["title"]
        assert "超强吸力" in results[0]["snippet"]


def test_full_multi_agent_research_flow(research_llm):
    """测试端到端的原生工具调用多智能体调研系统（领域守卫 + 证据账本 + 研报收敛）。

    关键词「磁吸手机壳」不含工厂/出厂/1688/跨境等供应链信号，领域硬守卫
    仅放行全网 MCP 工具并裁掉越权货源子任务，最终收敛生成研报。
    """
    mock_llm = MagicMock()
    mock_llm.chat.return_value = "# 磁吸支架手机壳电商市场调研报告\n\n## 1. 市场概览\n全网需求旺盛。\n\n## 2. 选品建议\n紧扣核心卖点。"
    scripted(
        mock_llm,
        lead=[
            tool_call(
                "spawn_subagent",
                reason="检索全网磁吸手机壳主流款式与用户评价",
                outline=["市场概览", "竞品痛点", "选品建议"],
                subtasks=[
                    {
                        "role": "research.market_intelligence",
                        "goal": "采集磁吸手机壳全网口碑与价位",
                        "suggested_tools": ["search_web", "search_1688"],
                        "seed_queries": ["磁吸手机壳"],
                        "channel_hint": "web",
                    }
                ],
            ),
            tool_call(
                "finalize_report",
                reason="已获得充分全网实证",
                outline=["市场概览", "竞品痛点", "选品建议"],
            ),
        ],
        subagent=[
            tool_call("search_web", query="磁吸手机壳"),
            tool_call(
                "submit_findings",
                findings_summary="全网搜索发现：主流款式为超薄磁吸，热销价 39.9 元。",
                key_metrics=["热销价39.9元"],
            ),
        ],
    )

    progress_stages = []

    def on_progress(stage: str, pct: int):
        """记录子智能体进度回调。

        Args:
            stage: 阶段标识。
            pct: 进度百分比。
        """
        progress_stages.append((stage, pct))

    with research_llm(mock_llm):
        with patch(
            "taozhi.infrastructure.tools.search_web.search_web",
            return_value=[{"title": "磁吸壳测评", "snippet": "热销39.9元"}],
        ):
            result = execute_autonomous_agents(keyword="磁吸手机壳", emit_event_fn=on_progress)

    assert "report" in result
    assert "磁吸支架手机壳电商市场调研报告" in result["report"]
    assert len(result["outline"]) == 3
    assert len(result["platforms"]) == 1
    assert result["platforms"][0]["name"] == "web"
    assert len(result["subagents"]) == 2
    assert len(progress_stages) > 0
    assert any(pct == 100 for _, pct in progress_stages)
