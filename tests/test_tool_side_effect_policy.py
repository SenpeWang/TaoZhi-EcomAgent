"""工具副作用治理策略单元测试：只读重试、写超时 unknown、稳定业务幂等键与非只读禁并行。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from taozhi.domain.agent.contracts import ToolExecution, summarize_outcome
from taozhi.domain.tool_result import ToolOutcome, build_business_idempotency_key
from taozhi.infrastructure.mcp import adapter as adapter_mod
from taozhi.infrastructure.mcp.adapter import McpClientAdapter
from taozhi.infrastructure.mcp.protocol import McpCallToolResult, McpContentItem, McpToolDefinition
from taozhi.infrastructure.mcp.registry import RegisteredTool
from taozhi.infrastructure.tools.outcome import execute_tool_with_outcome


def test_business_idempotency_key_is_deterministic_and_ignores_volatile_ids() -> None:
    """业务幂等键由业务操作决定，不受每次变化的 call_id/request_id/timeout 影响。"""
    key_a = build_business_idempotency_key(
        tenant_id="t1",
        scope_id="order_sync_001",
        tool_name="update_price",
        business_args={"sku": "YL-040", "price": 99.0, "call_id": "call_1", "timeout": 10},
    )
    key_b = build_business_idempotency_key(
        tenant_id="t1",
        scope_id="order_sync_001",
        tool_name="update_price",
        business_args={"price": 99.0, "sku": "YL-040", "call_id": "call_2", "timeout": 30},
    )
    key_c = build_business_idempotency_key(
        tenant_id="t1",
        scope_id="order_sync_001",
        tool_name="update_price",
        business_args={"sku": "YL-040", "price": 88.0},
    )
    assert key_a == key_b
    assert key_a.startswith("idem_")
    assert key_a != key_c


def test_read_only_tool_retries_on_timeout_and_succeeds() -> None:
    """只读工具在首次超时后允许按 max_retries 重试并最终成功。"""
    calls = 0

    def _flaky_read() -> list[dict[str, Any]]:
        """首次抛出超时，第二次返回正常结果。"""
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("transient timeout")
        return [{"title": "ok"}]

    outcome = execute_tool_with_outcome(
        "search_documents",
        _flaky_read,
        {},
        read_only=True,
        max_retries=2,
    )
    assert calls == 2
    assert outcome.status == "ok"
    assert outcome.attempts == 2


def test_write_tool_without_idempotency_key_executes_once_and_marks_unknown() -> None:
    """无幂等键的写操作严格只执行一次，已发出后超时标为 unknown 且禁止重试。"""
    calls = 0

    def _timeout_write() -> dict[str, Any]:
        """模拟写请求发出后等待回执超时。"""
        nonlocal calls
        calls += 1
        raise TimeoutError("server did not reply in time")

    outcome = execute_tool_with_outcome(
        "create_refund",
        _timeout_write,
        {},
        read_only=False,
        max_retries=3,
        idempotency_key="",
    )
    assert calls == 1
    assert outcome.status == "unknown"
    assert outcome.dispatched is True
    assert outcome.retryable is False
    assert outcome.attempts == 1
    assert outcome.error_code == "tool.write_timeout_unknown"
    assert "unknown" in summarize_outcome(outcome)
    assert ToolExecution(name="create_refund", parameters={}, status=outcome.status).failed is True


def test_write_tool_with_idempotency_key_retries_with_same_key_and_preserves_unknown() -> None:
    """支持幂等键的写操作可带同一个业务幂等键重试；若最终仍超时则标为 unknown 并保留该键。"""
    seen_keys: list[str] = []

    class _FakeServer:
        """模拟支持 idempotency_key 的 MCP 写工具服务端。"""

        def list_tools(self) -> list[McpToolDefinition]:
            """返回单个带 idempotency_key 入参的写工具定义。"""
            return [
                McpToolDefinition(
                    name="sync_erp_order",
                    description="同步 ERP 订单",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "order_no": {"type": "string"},
                            "idempotency_key": {"type": "string"},
                        },
                    },
                )
            ]

        def call_tool(self, name: str, arguments: dict[str, Any]) -> McpCallToolResult:
            """记录每次收到的幂等键，首次超时、第二次成功。"""
            seen_keys.append(str(arguments.get("idempotency_key") or ""))
            if len(seen_keys) == 1:
                return McpCallToolResult(
                    content=[
                        McpContentItem(
                            text='{"error":"gateway timeout","code":"tool.timeout","category":"timeout","retryable":true}'
                        )
                    ],
                    isError=True,
                )
            return McpCallToolResult(content=[McpContentItem(text='{"synced": true}')])

    fake_reg = RegisteredTool(
        name="sync_erp_order",
        description="同步 ERP 订单",
        input_model=cast(Any, SimpleNamespace),
        output_schema={},
        handler=lambda **_: {},
        read_only=False,
        idempotent=True,
        max_retries=2,
        idempotency_key_param="idempotency_key",
    )
    adapter = McpClientAdapter(server=cast(Any, _FakeServer()))
    orig_get = adapter_mod.get_registered_tool
    adapter_mod.get_registered_tool = lambda name: fake_reg if name == "sync_erp_order" else None
    try:
        outcome = adapter.call_tool("sync_erp_order", {"order_no": "ORD-2026-01"})
    finally:
        adapter_mod.get_registered_tool = orig_get

    assert outcome.status == "ok"
    assert outcome.attempts == 2
    assert len(seen_keys) == 2
    assert seen_keys[0] == seen_keys[1]
    assert seen_keys[0].startswith("idem_")
    assert outcome.idempotency_key == seen_keys[0]

    always_timeout = execute_tool_with_outcome(
        "sync_erp_order",
        lambda: (_ for _ in ()).throw(TimeoutError("still timing out")),
        {},
        read_only=False,
        max_retries=1,
        idempotency_key=seen_keys[0],
    )
    assert always_timeout.status == "unknown"
    assert always_timeout.attempts == 2
    assert always_timeout.retryable is False
    assert always_timeout.idempotency_key == seen_keys[0]
    assert isinstance(always_timeout, ToolOutcome)
