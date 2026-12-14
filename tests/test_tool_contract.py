"""MCP 工具描述、参数 schema 与实现签名的一致性契约。"""

from __future__ import annotations

import inspect
import threading
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from taozhi.application.research import coordinator_tool
from taozhi.application.research.hooks import RuntimeHooks
from taozhi.application.research.lead_actions import _ACTION_TOOLS
from taozhi.application.research.quick_answer import _QuickAnswerRun
from taozhi.application.research.schemas import (
    InterruptAgentArguments,
    SendSubagentMessageArguments,
    SubagentFindingsSchema,
)
from taozhi.application.research.subagents import _SubagentReAct
from taozhi.domain.research import classify_research_scope
from taozhi.domain.tool_result import ToolOutcome
from taozhi.infrastructure.mcp.adapter import McpClientAdapter
from taozhi.infrastructure.mcp.protocol import McpToolDefinition
from taozhi.infrastructure.mcp.server import EcommerceMcpServer
from taozhi.infrastructure.tools import (
    business_tools,
    current_time,
    dataset_analytics,
    exchange_rate,
    product_detail,
    search_1688,
    search_amazon,
    search_documents,
    search_web,
    unit_economics,
    web_scraper,
    workspace_artifact,
)

TOOL_FUNCTIONS = {
    "search_amazon": search_amazon.search_amazon,
    "search_1688": search_1688.search_1688,
    "search_web": search_web.search_web,
    "fetch_product_detail": product_detail.fetch_product_detail,
    "fetch_web_page": web_scraper.fetch_web_page,
    "search_documents": search_documents.search_documents,
    "read_document_section": search_documents.read_document_section,
    "query_business_metrics": business_tools.query_business_metrics,
    "query_internal_inventory": business_tools.query_internal_inventory,
    "get_exchange_rate": exchange_rate.get_exchange_rate,
    "get_current_time": current_time.get_current_time,
    "calculate_unit_economics": unit_economics.calculate_unit_economics,
    "analyze_dataset": dataset_analytics.analyze_dataset,
    "read_workspace_artifact": workspace_artifact.read_workspace_artifact,
}

DESCRIPTION_KEYWORDS = {
    "search_amazon": (
        "Amazon",
        "amazon-gateway",
        "DuckDuckGo",
        "Bing",
        "fetch_product_detail",
        "search_1688",
    ),
    "search_1688": ("1688", "网关", "采集器", "fetch_product_detail", "search_amazon", "空列表"),
    "search_web": ("exa-mcp", "Bing", "DuckDuckGo", "fetch_web_page", "search_documents", "空列表"),
    "fetch_product_detail": ("amazon", "1688", "SSRF", "search_amazon", "fetch_web_page"),
    "fetch_web_page": ("公网", "2 MiB", "SSRF", "fetch_product_detail", "truncated"),
    "search_documents": (
        "RBAC",
        "mode=search",
        "mode=list",
        "read_document_section",
        "query_business_metrics",
    ),
    "read_document_section": (
        "doc_id",
        "RBAC",
        "search_documents",
        "read_workspace_artifact",
        "403",
    ),
    "query_business_metrics": (
        "action=list",
        "action=query",
        "RBAC",
        "query_internal_inventory",
        "403",
    ),
    "query_internal_inventory": ("stock", "orders", "query_business_metrics", "available=false"),
    "get_exchange_rate": ("ISO 4217", "1.0", "calculate_unit_economics", "1 小时"),
    "get_current_time": ("IANA", "非幂等", "query_internal_inventory"),
    "calculate_unit_economics": ("mode=standard", "mode=fba", "analyze_dataset", "实时汇率"),
    "analyze_dataset": ("P25", "敏感性矩阵", "calculate_unit_economics"),
    "read_workspace_artifact": ("工作区", "403", "read_document_section", "exists=false"),
}


def _tools():
    """返回 MCP 服务器暴露的工具映射。"""
    return {tool.name: tool for tool in EcommerceMcpServer().list_tools()}


def test_every_tool_description_covers_real_behavior():
    """工具描述必须覆盖真实降级链、返回形态或安全限制。"""
    for name, keywords in DESCRIPTION_KEYWORDS.items():
        description = _tools()[name].description
        assert description.strip()
        for keyword in keywords:
            assert keyword in description, (name, keyword, description)


def test_every_tool_has_closed_schema():
    """工具参数必须是闭合对象，避免模型传入未声明字段。"""
    for name, tool in _tools().items():
        schema = tool.inputSchema
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert schema["properties"]


def test_schema_parameters_and_defaults_match_function_signature():
    """schema 的属性名、必填项和默认值必须与真实实现签名一致。"""
    for name, tool in _tools().items():
        schema = tool.inputSchema
        signature = inspect.signature(TOOL_FUNCTIONS[name])
        properties = schema["properties"]
        assert set(properties) == set(signature.parameters), name
        required = {
            parameter.name
            for parameter in signature.parameters.values()
            if parameter.default is inspect.Parameter.empty
        }
        assert set(schema.get("required") or ()) == required, name
        for property_name, specification in properties.items():
            if "default" not in specification:
                continue
            assert signature.parameters[property_name].default == specification["default"], (
                name,
                property_name,
            )


def test_blank_required_strings_are_rejected():
    """必填字符串必须有最小长度，空值在 schema 层直接拒绝。"""
    server = EcommerceMcpServer()
    for name, arguments in (
        ("search_web", {"query": ""}),
        ("search_amazon", {"query": ""}),
        ("search_1688", {"query": ""}),
        ("fetch_web_page", {"url": ""}),
        ("fetch_product_detail", {"platform": "amazon", "target": ""}),
        ("search_documents", {"mode": "search", "query": ""}),
        ("query_business_metrics", {"action": "query"}),
    ):
        assert server.call_tool(name, arguments).isError, (name, arguments)


def test_numeric_parameters_reject_out_of_range_values():
    """limit/timeout/max_chars 的边界必须由服务端统一拦截。"""
    server = EcommerceMcpServer()
    for arguments in (
        {"query": "case", "limit": 0},
        {"query": "case", "limit": 51},
        {"query": "case", "timeout": 0},
        {"query": "case", "timeout": 121},
    ):
        assert server.call_tool("search_web", arguments).isError
    assert server.call_tool(
        "fetch_web_page", {"url": "https://example.com", "max_chars": 100}
    ).isError
    assert server.call_tool(
        "fetch_web_page", {"url": "https://example.com", "max_chars": 30000}
    ).isError


def test_adapter_and_server_apply_schema_defaults_before_handler():
    """服务端与适配器按 schema 补齐默认值；适配器只下调超时，不发明 30 秒。"""
    server = EcommerceMcpServer()
    captured: dict = {}

    def handler(arguments):
        """记录参数并返回空结果的工具处理器桩。

        Args:
            arguments: 工具调用参数。
        """
        captured.clear()
        captured.update(arguments)
        return []

    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            "timeout": {"type": "number", "default": 12.0, "minimum": 1, "maximum": 120},
        },
        "required": ["query"],
        "additionalProperties": False,
    }
    server.register_tool(
        McpToolDefinition(name="capture_tool", description="测试工具", inputSchema=schema), handler
    )

    server.call_tool("capture_tool", {"query": "x"})
    assert captured == {"query": "x", "limit": 10, "timeout": 12.0}

    adapter = McpClientAdapter(server=server)
    adapter.call_tool("capture_tool", {"query": "x"}, remaining_seconds=450)
    assert captured["timeout"] == 12.0

    adapter.call_tool("capture_tool", {"query": "x"}, remaining_seconds=5)
    assert captured["timeout"] == 5.0


def test_subagent_findings_tool_declares_closed_schema():
    """子智能体交卷工具必须是闭合 JSON Schema，字段与业务契约一致。"""
    schema = SubagentFindingsSchema.model_json_schema()
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["findings_summary"]
    assert {"findings_summary", "key_metrics", "gaps_or_errors"} == set(schema["properties"])


def test_every_tool_declares_closed_output_schema():
    """每个工具都必须声明闭合的输出 schema，供模型与测试共用。"""
    for name, tool in _tools().items():
        schema = tool.outputSchema
        assert schema is not None, name
        node = schema["items"] if schema.get("type") == "array" else schema
        assert node["additionalProperties"] is False, name
        assert node["properties"], name
        assert set(node["required"]) == set(node["properties"]), name


def test_output_schema_matches_real_normalized_fields(monkeypatch):
    """输出 schema 的字段必须与真实归一化结果逐字段一致。"""
    tools = _tools()
    web_items = search_web._normalize_items(
        [{"title": "标题", "url": "https://example.com/a", "snippet": "", "source": "duckduckgo"}],
        5,
    )
    monkeypatch.setattr(
        search_amazon,
        "search_duckduckgo_html",
        lambda *_args, **_kwargs: [
            {
                "title": "Case",
                "snippet": "Protective cover $9.99",
                "url": "https://www.amazon.com/dp/B0REAL1234",
                "source": "duckduckgo",
            }
        ],
    )
    amazon_items = search_amazon._fallback_search_amazon(
        "case",
        limit=5,
        timeout=12.0,
        engine=search_amazon.search_duckduckgo_html,
        source="amazon-ddg",
    )
    sourcing_items = search_1688._normalize_items(
        {
            "items": [
                {
                    "title": "源头厂",
                    "url": "detail.1688.com/offer/1.html",
                    "price": "18.5",
                    "moq": 2,
                }
            ]
        },
        5,
        source="1688-gateway",
    )

    for name, items in {
        "search_web": web_items,
        "search_amazon": amazon_items,
        "search_1688": sourcing_items,
    }.items():
        assert items, name
        expected = set(tools[name].outputSchema["items"]["properties"])
        for item in items:
            assert set(item) == expected, (name, sorted(item))

    fetch_item = web_scraper._error("https://example.com", "失败", "CODE")
    assert set(fetch_item) == set(tools["fetch_web_page"].outputSchema["properties"])
    clock_item = current_time.get_current_time("UTC")
    assert set(clock_item) == set(tools["get_current_time"].outputSchema["properties"])


def test_amazon_output_drops_legacy_dual_fields():
    """Amazon 输出不得同时保留字符串与数值两份评分/价格字段。"""
    schema = _tools()["search_amazon"].outputSchema["items"]["properties"]
    assert "rating" not in schema and "rating_score" not in schema
    assert "price" not in schema
    assert {"price_text", "price_value", "currency", "rating_value", "price_source"} <= set(schema)


def test_lead_team_tools_have_closed_documented_schemas():
    """8 个 Lead Team 工具与嵌套对象必须闭合、字段含描述且关键入参必填。"""
    assert set(_ACTION_TOOLS) == {
        "team_task_create",
        "spawn_subagent",
        "wait_subagents",
        "send_subagent_message",
        "interrupt_agent",
        "call_tool",
        "quick_answer",
        "finalize_report",
    }
    for name, (description, model) in _ACTION_TOOLS.items():
        assert len(description.strip()) >= 12, name
        schema = model.model_json_schema()
        assert schema["type"] == "object", name
        assert schema["additionalProperties"] is False, name
        assert "reason" in (schema.get("required") or ()), name
        for prop_name, prop_spec in schema["properties"].items():
            assert str(prop_spec.get("description") or "").strip(), (name, prop_name)
        for def_name, def_spec in (schema.get("$defs") or {}).items():
            assert def_spec["additionalProperties"] is False, (name, def_name)
            for prop_name, prop_spec in def_spec["properties"].items():
                assert str(prop_spec.get("description") or "").strip(), (name, def_name, prop_name)

    assert "subtasks" in _ACTION_TOOLS["team_task_create"][1].model_json_schema()["required"]
    assert "tool_name" in _ACTION_TOOLS["call_tool"][1].model_json_schema()["required"]
    assert "message" in _ACTION_TOOLS["send_subagent_message"][1].model_json_schema()["required"]
    step_def = _ACTION_TOOLS["team_task_create"][1].model_json_schema()["$defs"][
        "LeadTaskStepSchema"
    ]
    assert step_def["properties"]["id"]["minimum"] == 1


def test_lead_and_subagent_argument_validators_reject_empty_targets():
    """消息/中断工具不得同时省略目标；交卷工具禁止提交空摘要。"""
    with pytest.raises(ValidationError):
        SendSubagentMessageArguments(reason="补充要求", message="继续查")
    with pytest.raises(ValidationError):
        InterruptAgentArguments(reason="跑偏")
    with pytest.raises(ValidationError):
        SubagentFindingsSchema(findings_summary="")


def test_mcp_validation_rejects_whitespace_and_returns_specific_errors():
    """纯空白必填参数必须被拒，且报错包含具体字段名便于模型自纠。"""
    server = EcommerceMcpServer()
    blank = server.call_tool("search_web", {"query": "   "})
    assert blank.isError
    assert "query" in blank.content[0].text

    missing = server.call_tool("search_1688", {})
    assert missing.isError
    assert "query" in missing.content[0].text

    bad_range = server.call_tool(
        "read_document_section", {"doc_id": "DOC_001", "page_start": 5, "page_end": 2}
    )
    assert bad_range.isError
    assert "page_end" in bad_range.content[0].text

    unpaired_dates = server.call_tool(
        "query_business_metrics", {"action": "query", "query": "销售额", "start_date": "2026-01-01"}
    )
    assert unpaired_dates.isError
    assert "start_date" in unpaired_dates.content[0].text

    extra = server.call_tool("search_web", {"query": "case", "bogus": 1})
    assert extra.isError
    assert "bogus" in extra.content[0].text


def test_amazon_gateway_channel_normalizes_to_output_schema(monkeypatch):
    """Amazon 外部网关返回必须严格归一化为 _OUTPUT_AMAZON 的 11 个闭合字段。"""
    monkeypatch.setenv("ECOM_AMAZON_SEARCH_URL", "https://gw.test/amazon")

    class _Resp:
        """模拟 Amazon 网关响应。"""

        def raise_for_status(self):
            """模拟 HTTP 200 成功。"""
            return None

        def json(self):
            """返回精简网关载荷，含非标字段与缺失可选字段。"""
            return {
                "items": [
                    {
                        "title": "MagSafe Case",
                        "asin": "B0GATEWAY1",
                        "price": "$19.99",
                        "extra_noise": "ignored",
                    }
                ]
            }

    class _Client:
        """模拟 httpx.Client。"""

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def post(self, *_args, **_kwargs):
            """返回预置响应。"""
            return _Resp()

    monkeypatch.setattr(search_amazon.httpx, "Client", lambda **_kw: _Client())
    result = search_amazon._gateway_channel("case", 5, 5.0)
    assert result.status == "ok"
    expected_fields = set(_tools()["search_amazon"].outputSchema["items"]["properties"])
    item = result.items[0]
    assert set(item) == expected_fields
    assert item["url"] == "https://www.amazon.com/dp/B0GATEWAY1"
    assert item["price_value"] == 19.99
    assert item["currency"] == "USD"
    assert item["price_source"] == "gateway"
    assert item["source"] == "amazon-gateway"


def test_subagent_and_quick_answer_forward_output_schema():
    """子智能体与速答 Worker 构造的模型工具声明必须透传 output_schema。"""
    specs = McpClientAdapter().list_tool_specs(["search_web"])
    quick = _QuickAnswerRun(
        hooks=RuntimeHooks(),
        adapter=McpClientAdapter(),
        scope=classify_research_scope("手机壳价格"),
        query="手机壳价格",
        keyword="手机壳",
        remaining_seconds=10.0,
    )
    quick_tools = quick.tools(specs)
    assert quick_tools[0].spec.output_schema == specs[0]["outputSchema"]

    from taozhi.config import get_settings
    from taozhi.domain.research import SubagentTaskSpec

    react = _SubagentReAct(
        task=SubagentTaskSpec(task_id="t1", role="research.market_intelligence", goal="调研"),
        scope=classify_research_scope("手机壳价格"),
        hooks=RuntimeHooks(),
        workspace=MagicMock(),
        mcp_client=McpClientAdapter(),
        mcp_specs=specs,
        keyword="手机壳",
        query="手机壳价格",
        settings=get_settings(),
        timeout_seconds=10.0,
        started_at=0.0,
        cancel_event=threading.Event(),
        steering_messages=[],
    )
    sub_tools = react.tools()
    assert sub_tools[0].spec.output_schema == specs[0]["outputSchema"]


def test_coordinator_tool_maps_search_1688_to_query_and_sourcing_channel(monkeypatch):
    """协调员直接调用 search_1688 时必须映射 query 参数并归入 sourcing 渠道。"""
    captured: dict = {}

    class _FakeAdapter:
        """记录 call_tool 入参的模拟适配器。"""

        def call_tool(self, tool_name, arguments, **_kwargs):
            """记录工具名与入参，返回模拟 1688 条目。"""
            captured["tool_name"] = tool_name
            captured["arguments"] = dict(arguments)
            return ToolOutcome(
                tool_name=tool_name,
                status="ok",
                dispatched=True,
                items=[{"title": "东莞源头厂", "url": "https://detail.1688.com/offer/1.html"}],
                data_count=1,
                elapsed=0.1,
            )

    monkeypatch.setattr(coordinator_tool, "get_mcp_client", lambda: _FakeAdapter())
    delta = coordinator_tool.coordinator_tool_node(
        {
            "job_id": "job_1688",
            "user_query": "查保温杯 1688 出厂价",
            "keyword": "保温杯",
            "tool_name": "search_1688",
            "query_or_url": "不锈钢保温杯",
            "coordinator_tool_calls": 0,
            "steering_inbox": [],
            "hook_run_id": "",
        }
    )
    assert captured == {"tool_name": "search_1688", "arguments": {"query": "不锈钢保温杯"}}
    evidence = delta["evidence_pool"][0]
    assert evidence["channel"] == "sourcing"
    assert "sourcing" in evidence["platform_items"]
    assert delta["coordinator_tool_calls"] == 1


def test_tdqs_server_coherence_count_naming_and_param_consistency():
    """TDQS Server Coherence：工具数量收敛在 3-15 之间、蛇形命名统一、搜索参数一致且无废弃旧名。"""
    import re

    tools = _tools()
    assert 3 <= len(tools) <= 15
    assert set(tools) == set(TOOL_FUNCTIONS)
    legacy_names = {
        "list_documents",
        "list_business_metrics",
        "fetch_amazon_listing",
        "fetch_1688_offer_detail",
        "calculate_fba_landed_cost",
    }
    assert legacy_names.isdisjoint(tools)
    for name, tool in tools.items():
        assert re.fullmatch(r"[a-z]+(?:_[a-z0-9]+)+", name), name
        if name.startswith("search_"):
            assert "query" in tool.inputSchema["properties"], name


def test_tdqs_annotations_complete_and_propagated_without_contradiction():
    """TDQS 行为透明度：全部工具与适配器必须透传 4 项布尔注解且无自相矛盾。"""
    adapter = McpClientAdapter()
    specs = {item["name"]: item for item in adapter.list_tool_specs()}
    open_world_expected = {
        "search_amazon",
        "search_1688",
        "search_web",
        "fetch_product_detail",
        "fetch_web_page",
        "get_exchange_rate",
        "calculate_unit_economics",
    }
    for name, tool in _tools().items():
        ann = tool.annotations.model_dump()
        assert set(ann) == {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
        assert all(isinstance(v, bool) for v in ann.values()), name
        assert ann["readOnlyHint"] is True and ann["destructiveHint"] is False, name
        assert ann["idempotentHint"] is (name != "get_current_time"), name
        assert ann["openWorldHint"] is (name in open_world_expected), name
        assert specs[name]["annotations"] == ann, name
        if not ann["openWorldHint"]:
            assert (
                "不访问外部网络" in tool.description
                or "不联网" in tool.description
                or "无外部网络" in tool.description
            ), name

    from taozhi.config import get_settings
    from taozhi.domain.research import SubagentTaskSpec

    react = _SubagentReAct(
        task=SubagentTaskSpec(task_id="t1", role="research.market_intelligence", goal="调研"),
        scope=classify_research_scope("手机壳价格"),
        hooks=RuntimeHooks(),
        workspace=MagicMock(),
        mcp_client=adapter,
        mcp_specs=[specs["search_web"], specs["get_current_time"]],
        keyword="手机壳",
        query="手机壳价格",
        settings=get_settings(),
        timeout_seconds=10.0,
        started_at=0.0,
        cancel_event=threading.Event(),
        steering_messages=[],
    )
    by_name = {tool.spec.name: tool for tool in react.tools()}
    assert by_name["search_web"].read_only is True
    assert by_name["get_current_time"].read_only is True


def test_tdqs_descriptions_and_parameter_coverage_meet_rubric_gates():
    """TDQS 工具内质量门禁：100% 参数带语义描述，工具描述精炼清晰且含适用/不适用消歧边界。"""
    for name, tool in _tools().items():
        desc = tool.description.strip()
        assert 40 <= len(desc) <= 320, (name, len(desc))
        assert desc.lower() != name.replace("_", " "), name
        assert "适用：" in desc and ("不适用：" in desc or "改用" in desc), name
        props = tool.inputSchema["properties"]
        assert props, name
        for prop_name, prop_spec in props.items():
            assert str(prop_spec.get("description") or "").strip(), (name, prop_name)
