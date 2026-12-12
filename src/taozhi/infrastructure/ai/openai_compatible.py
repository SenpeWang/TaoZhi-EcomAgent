"""OpenAI-compatible Provider：把 OpenAI Chat Completions 归一为 StreamEvent。"""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Callable, Iterator

from taozhi.domain.ai.types import (
    AssistantMessage,
    Context,
    Model,
    StreamEvent,
    SystemMessage,
    Tool,
    ToolCall,
    ToolResultMessage,
    Usage,
    UserMessage,
)


@dataclass(frozen=True)
class ProviderConfig:
    """单个 OpenAI-compatible 通道配置。"""

    id: str
    name: str
    base_url: str
    api_key: str
    models: tuple[Model, ...]
    timeout: float = 120.0
    budget_seconds: float = 180.0


class OpenAICompatibleProvider:
    """一个 Provider 对应一个 OpenAI-compatible 端点。"""

    def __init__(self, config: ProviderConfig, *, client_factory: Callable[[], Any] | None = None) -> None:
        """保存配置；client_factory 便于测试与组合根注入。"""
        self.id = config.id
        self.name = config.name
        self._config = config
        self._client_factory = client_factory or self._default_client

    def _default_client(self) -> Any:
        """按配置创建 OpenAI 客户端；网络超时不超过单次调用预算且不做 SDK 重试。"""
        import httpx
        from openai import OpenAI

        timeout = self._request_timeout()
        return OpenAI(
            api_key=self._config.api_key,
            base_url=self._config.base_url,
            timeout=timeout,
            max_retries=0,
            http_client=httpx.Client(timeout=timeout),
        )

    def _request_timeout(self) -> float:
        """返回单次请求的网络超时：通道超时与调用预算取较小值。

        Returns:
            超时秒数。
        """
        timeout = float(self._config.timeout)
        budget = float(self._config.budget_seconds)
        return min(timeout, budget) if budget > 0 else timeout

    def models(self) -> tuple[Model, ...]:
        """返回该通道模型目录。"""
        return self._config.models

    @staticmethod
    def _parse_tool_arguments(raw_args: str) -> dict[str, Any]:
        """解析工具调用 JSON 参数并在格式非法或非对象时返回可自纠哨兵。"""
        text = raw_args or "{}"
        try:
            parsed_args = json.loads(text)
            if not isinstance(parsed_args, dict):
                return {
                    "__malformed_json__": text,
                    "__parse_error__": f"expected JSON object, got {type(parsed_args).__name__}",
                }
            return parsed_args
        except json.JSONDecodeError as exc:
            return {
                "__malformed_json__": text,
                "__parse_error__": f"{type(exc).__name__}: {exc}",
            }

    def stream(self, model: Model, context: Context) -> Iterator[StreamEvent]:
        """调用 Chat Completions 并返回归一化事件流。"""
        tool_buffers: dict[int, dict[str, Any]] = {}
        usage: Usage | None = None
        client: Any = None
        try:
            client = self._client_factory()
            request: dict[str, Any] = {
                "model": model.id,
                "messages": self._messages(context),
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if context.tools:
                request["tools"] = [self._tool(tool) for tool in context.tools]
            if context.max_tokens is not None:
                request["max_tokens"] = int(context.max_tokens)
            if context.response_format is not None:
                request["response_format"] = dict(context.response_format)
            for chunk in client.chat.completions.create(**request):
                usage = self._usage(chunk) or usage
                if not getattr(chunk, "choices", None):
                    continue
                choice = chunk.choices[0]
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue
                content = getattr(delta, "content", None)
                if content:
                    yield StreamEvent(type="text_delta", delta=str(content))
                for call in getattr(delta, "tool_calls", None) or []:
                    index = int(getattr(call, "index", 0) or 0)
                    buffer = tool_buffers.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    if getattr(call, "id", None):
                        buffer["id"] = str(call.id)
                    function = getattr(call, "function", None)
                    if function is not None:
                        if getattr(function, "name", None):
                            buffer["name"] = str(function.name)
                        if getattr(function, "arguments", None):
                            buffer["arguments"] += str(function.arguments)
            for index in sorted(tool_buffers):
                buffer = tool_buffers[index]
                arguments = self._parse_tool_arguments(buffer["arguments"])
                yield StreamEvent(
                    type="tool_call",
                    tool_call=ToolCall(id=buffer["id"] or f"call_{index}", name=buffer["name"], arguments=arguments),
                )
            yield StreamEvent(type="done", usage=usage)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            yield StreamEvent(type="error", error=message)
            yield StreamEvent(type="done", error=message)
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    def complete(self, model: Model, context: Context) -> AssistantMessage:
        """非流式完成：直接走 HTTP 传输层，保留结构化格式与畸形参数自纠。"""
        import httpx

        try:
            request: dict[str, Any] = {
                "model": model.id,
                "messages": self._messages(context),
                "stream": False,
            }
            if context.tools:
                request["tools"] = [self._tool(tool) for tool in context.tools]
            if context.max_tokens is not None:
                request["max_tokens"] = int(context.max_tokens)
            if context.response_format is not None:
                request["response_format"] = dict(context.response_format)
            response = httpx.post(
                self._config.base_url.rstrip("/") + "/chat/completions",
                headers={"Authorization": f"Bearer {self._config.api_key}"},
                json=request,
                timeout=self._request_timeout(),
            )
            response.raise_for_status()
            payload = response.json()
            choice = payload["choices"][0]
            message = choice.get("message") or {}
            calls = []
            for index, call in enumerate(message.get("tool_calls") or []):
                function = call.get("function") or {}
                calls.append(ToolCall(
                    id=str(call.get("id") or f"call_{index}"),
                    name=str(function.get("name") or ""),
                    arguments=self._parse_tool_arguments(str(function.get("arguments") or "{}")),
                ))
            finish = str(choice.get("finish_reason") or "")
            usage = payload.get("usage") or {}
            details = usage.get("prompt_tokens_details") or {}
            return AssistantMessage(
                content=str(message.get("content") or ""),
                tool_calls=tuple(calls),
                stop_reason=(
                    "tool_calls" if calls else "length" if finish == "length" else "stop"
                ),
                usage=Usage(
                    input_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                    cache_read_tokens=(int(details["cached_tokens"]) if details.get("cached_tokens") is not None else None),
                    total_tokens=int(usage.get("total_tokens") or 0) or None,
                ),
            )
        except Exception as exc:
            return AssistantMessage(stop_reason="error", error=f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _tool(tool: Tool) -> dict[str, Any]:
        """把公共 Tool 转为 Chat Completions 声明。"""
        declaration: dict[str, Any] = {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": dict(tool.parameters),
            },
        }
        return declaration

    @staticmethod
    def _messages(context: Context) -> list[dict[str, Any]]:
        """把 Context 转为 Chat Completions 消息。"""
        messages: list[dict[str, Any]] = []
        if context.system_prompt:
            messages.append({"role": "system", "content": context.system_prompt})
        for message in context.messages:
            if isinstance(message, SystemMessage):
                messages.append({"role": "system", "content": message.content})
            elif isinstance(message, UserMessage):
                messages.append({"role": "user", "content": message.content})
            elif isinstance(message, AssistantMessage):
                payload: dict[str, Any] = {"role": "assistant", "content": message.content or None}
                if message.tool_calls:
                    payload["tool_calls"] = [
                        {"id": call.id, "type": "function",
                         "function": {"name": call.name, "arguments": json.dumps(dict(call.arguments), ensure_ascii=False)}}
                        for call in message.tool_calls
                    ]
                messages.append(payload)
            elif isinstance(message, ToolResultMessage):
                messages.append({
                    "role": "tool",
                    "tool_call_id": message.tool_call_id,
                    "content": message.content,
                })
        return messages

    @staticmethod
    def _usage(chunk: Any) -> Usage | None:
        """从 chunk 读取 usage 与 cached tokens。"""
        raw = getattr(chunk, "usage", None)
        if raw is None:
            return None
        details = getattr(raw, "prompt_tokens_details", None)
        cached = getattr(details, "cached_tokens", None) if details is not None else None
        return Usage(
            input_tokens=int(getattr(raw, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(raw, "completion_tokens", 0) or 0),
            cache_read_tokens=(int(cached) if cached is not None else None),
            total_tokens=int(getattr(raw, "total_tokens", 0) or 0) or None,
        )


__all__ = ["OpenAICompatibleProvider", "ProviderConfig"]