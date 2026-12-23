"""MCP 智能体客户端适配器：结构化错误映射、Mission 单飞去重缓存与注入防护。"""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from typing import Any

from openinference.semconv.trace import SpanAttributes
from opentelemetry.trace import StatusCode

from taozhi.domain.text_guard import sanitize_tool_preview
from taozhi.domain.tool_context import current_mission_tool_cache, current_tool_principal
from taozhi.domain.tool_result import build_business_idempotency_key
from taozhi.infrastructure.observability.diagnostics import EVENT_NAME
from taozhi.infrastructure.observability.tracing import node_span, record_diagnostic
from taozhi.infrastructure.tools.outcome import (
    ToolOutcome,
    clamp_timeout_args,
    execute_tool_with_outcome,
)

from .registry import get_registered_tool
from .schema import apply_defaults
from .server import EcommerceMcpServer, default_mcp_server


class _McpToolCallError(RuntimeError):
    """MCP 服务端返回 isError=True 时的结构化异常传递载体。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "tool.error",
        category: str = "upstream",
        retryable: bool = False,
    ) -> None:
        self.code = code
        self.category = category
        self.retryable = retryable
        super().__init__(message)


def _sanitize_items(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """在适配器边界对外部条目常见文本字段执行注入净化。"""
    hit = False
    cleaned: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        copy_item = dict(item)
        for field in ("title", "snippet", "text", "description", "content"):
            val = copy_item.get(field)
            if isinstance(val, str) and val:
                safe_val, hits = sanitize_tool_preview(val)
                if hits:
                    hit = True
                copy_item[field] = safe_val
        cleaned.append(copy_item)
    return cleaned, hit


def _parse_error_envelope(raw_text: str) -> tuple[str, str, str, bool]:
    """解析 MCP 服务端返回的结构化错误信封。"""
    try:
        payload = json.loads(raw_text)
        if isinstance(payload, dict) and "message" in payload:
            return (
                str(payload.get("message") or raw_text),
                str(payload.get("error_code") or "tool.error"),
                str(payload.get("error_category") or "upstream"),
                bool(payload.get("retryable", False)),
            )
    except Exception:
        pass
    lowered = raw_text.lower()
    if "timeout" in lowered or "timed out" in lowered or "执行期限" in lowered:
        return raw_text, "tool.timeout", "timeout", True
    return raw_text, "tool.error", "upstream", False


class McpClientAdapter:
    """面向多智能体系统的标准 MCP 协议工具客户端。"""

    def __init__(self, server: EcommerceMcpServer | None = None) -> None:
        self.server = server or default_mcp_server

    def list_tool_specs(self, allowed_tools: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """通过 MCP tools/list 获取受允许工具的元数据与 Schema。"""
        allow_set = set(allowed_tools) if allowed_tools is not None else None
        specs: list[dict[str, Any]] = []
        for tool_def in self.server.list_tools():
            if allow_set is not None and tool_def.name not in allow_set:
                continue
            spec = {
                "name": tool_def.name,
                "description": tool_def.description,
                "inputSchema": tool_def.inputSchema,
                "annotations": tool_def.annotations.model_dump(),
            }
            if tool_def.outputSchema is not None:
                spec["outputSchema"] = tool_def.outputSchema
            specs.append(spec)
        return sorted(specs, key=lambda item: item["name"])

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        remaining_seconds: float | None = None,
        cancel_event: threading.Event | None = None,
        preview_chars: int = 3200,
    ) -> ToolOutcome:
        """通过 MCP tools/call 执行工具并返回归一化、净化及可缓存的 ToolOutcome。"""
        if remaining_seconds is not None and remaining_seconds < 1.0:
            return ToolOutcome(
                tool_name=tool_name,
                status="timeout",
                dispatched=False,
                error_reason="剩余时间预算不足 1 秒，跳过工具执行",
                error_code="tool.timeout",
                error_category="timeout",
                retryable=False,
            )

        schema = next(
            (tool.inputSchema for tool in self.server.list_tools() if tool.name == tool_name),
            {},
        )
        call_args = apply_defaults(schema, arguments)
        call_args = clamp_timeout_args(
            call_args,
            remaining_seconds=remaining_seconds,
            inject_timeout="timeout" in (schema.get("properties") or {}),
        )

        reg = get_registered_tool(tool_name)
        read_only = bool(reg.read_only) if reg is not None else False
        idempotency_key_param = str(reg.idempotency_key_param or "") if reg is not None else ""
        max_retries = int(reg.max_retries) if reg is not None else 0
        idempotency_key = ""
        if not read_only and idempotency_key_param:
            principal = current_tool_principal()
            tenant_id = getattr(principal, "tenant_id", "") if principal is not None else ""
            user_id = getattr(principal, "id", "") if principal is not None else ""
            existing_key = str(call_args.get(idempotency_key_param) or "").strip()
            idempotency_key = existing_key or build_business_idempotency_key(
                tenant_id=tenant_id,
                scope_id=user_id,
                tool_name=tool_name,
                business_args=call_args,
            )
            call_args = {**call_args, idempotency_key_param: idempotency_key}
        cache = current_mission_tool_cache()
        cache_key = ""
        owns_inflight = False
        if (
            cache is not None
            and reg is not None
            and reg.read_only
            and reg.idempotent
            and reg.cache_ttl_seconds > 0
        ):
            principal = current_tool_principal()
            tenant_id = getattr(principal, "tenant_id", "") if principal is not None else ""
            user_id = getattr(principal, "id", "") if principal is not None else ""
            cache_args = {k: v for k, v in call_args.items() if k != "timeout"}
            cache_key = cache.build_key(tenant_id, user_id, tool_name, cache_args)
            cached, hit = cache.get_or_acquire(cache_key)
            if hit and cached is not None:
                return ToolOutcome(
                    tool_name=cached.tool_name,
                    status=cached.status,
                    dispatched=False,
                    items=list(cached.items),
                    text_preview=cached.text_preview,
                    data_count=cached.data_count,
                    elapsed=0.0,
                    error_reason=cached.error_reason,
                    error_code=cached.error_code,
                    error_category=cached.error_category,
                    retryable=cached.retryable,
                    channel_used=cached.channel_used,
                    truncated=cached.truncated,
                    artifact_path=cached.artifact_path,
                    cache_hit=True,
                )
            owns_inflight = True

        def _invoke_mcp() -> Any:
            """执行一次 MCP tools/call 并解析结构化回执或错误信封。"""
            mcp_res = self.server.call_tool(tool_name, call_args)
            raw_text = mcp_res.content[0].text if mcp_res.content else ""
            if mcp_res.isError:
                msg, err_code, err_cat, retryable = _parse_error_envelope(raw_text)
                if err_cat == "timeout":
                    raise TimeoutError(msg or "MCP timeout")
                raise _McpToolCallError(
                    msg or "Unknown MCP error", code=err_code, category=err_cat, retryable=retryable
                )
            try:
                return json.loads(raw_text) if raw_text else []
            except Exception:
                return {"content": raw_text} if raw_text else []

        try:
            with node_span("mcp.call_tool", "TOOL", {SpanAttributes.TOOL_NAME: tool_name}) as span:
                outcome = execute_tool_with_outcome(
                    tool_name,
                    _invoke_mcp,
                    {},
                    remaining_seconds=remaining_seconds,
                    cancel_event=cancel_event,
                    preview_chars=preview_chars,
                    read_only=read_only,
                    max_retries=max_retries,
                    idempotency_key=idempotency_key,
                )
                injection_detected = False
                if (
                    outcome.items
                    and reg is not None
                    and tool_name not in ("search_documents", "read_document_section")
                ):
                    sanitized_items, injection_detected = _sanitize_items(outcome.items)
                    if injection_detected:
                        outcome = ToolOutcome(
                            tool_name=outcome.tool_name,
                            status=outcome.status,
                            dispatched=outcome.dispatched,
                            items=sanitized_items,
                            text_preview=sanitize_tool_preview(outcome.text_preview)[0],
                            data_count=outcome.data_count,
                            elapsed=outcome.elapsed,
                            error_reason=outcome.error_reason,
                            error_code=outcome.error_code,
                            error_category=outcome.error_category,
                            retryable=outcome.retryable,
                            channel_used=outcome.channel_used,
                            truncated=outcome.truncated,
                            artifact_path=outcome.artifact_path,
                            cache_hit=outcome.cache_hit,
                        )
                if span is not None:
                    span.set_attribute("tool.status", outcome.status)
                    span.set_attribute("tool.dispatched", outcome.dispatched)
                    span.set_attribute("tool.result_count", outcome.data_count)
                    span.set_attribute("tool.elapsed_ms", int(outcome.elapsed * 1000))
                    span.set_attribute("tool.truncated", outcome.truncated)
                    span.set_attribute("tool.cache_hit", outcome.cache_hit)
                    span.set_attribute("tool.injection_detected", injection_detected)
                    if outcome.error_code:
                        span.set_attribute("tool.error_code", outcome.error_code)
                    if outcome.error_category:
                        span.set_attribute("tool.error_category", outcome.error_category)
                    span.set_attribute("tool.retryable", outcome.retryable)
                    span.set_attribute("tool.attempts", outcome.attempts)
                    if outcome.idempotency_key:
                        span.set_attribute("tool.idempotency_key", outcome.idempotency_key)
                    if outcome.status in ("error", "timeout", "unknown", "cancelled"):
                        if not any(
                            e.name == EVENT_NAME and e.attributes.get("outcome") == "failed"
                            for e in span.events
                        ):
                            record_diagnostic(f"tool.{outcome.status}", "failed", publish_now=False)
                        span.set_attribute("error.type", outcome.error_code or outcome.status)
                        span.set_status(StatusCode.ERROR)
                if owns_inflight and cache is not None and reg is not None:
                    cache.complete(cache_key, outcome, reg.cache_ttl_seconds)
                    owns_inflight = False
                return outcome
        finally:
            if owns_inflight and cache is not None:
                cache.abort(cache_key)
