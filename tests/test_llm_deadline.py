"""模型调用中间件的硬预算、流式优先与截断重试契约。"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from taozhi.config import Settings
from taozhi.infrastructure.llm.client import LLMClient
from taozhi.infrastructure.llm.deadline import (
    ModelDeadlineExceeded,
    model_run_budget,
    remaining_run_seconds,
)


def _sse(payload: dict) -> bytes:
    """把单个分片编码为 SSE 事件。

    Args:
        payload: OpenAI 兼容分片字典。

    Returns:
        可直接写入连接的 SSE 字节串。
    """
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _chunk(delta: str, finish_reason: str | None = None, usage: dict | None = None) -> dict:
    """构造 OpenAI 兼容流式分片。

    Args:
        delta: 本片正文增量。
        finish_reason: 结束原因，仅末片携带。
        usage: 末片携带的真实用量。

    Returns:
        分片字典。
    """
    payload = {
        "id": "chatcmpl-fake",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "fake-model",
        "choices": [{"index": 0, "delta": {"content": delta} if delta else {}, "finish_reason": finish_reason}],
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


class _FakeProvider:
    """本地 OpenAI 兼容假供应商：记录请求并按脚本流式应答或挂起。"""

    def __init__(self) -> None:
        """启动本地监听线程并初始化应答参数。"""
        self.requests: list[dict] = []
        self.stall_seconds = 0.0
        self.gap_seconds = 0.0
        self.chunk_chars = 0
        self.script: list[tuple[str, str]] = []
        self._lock = threading.Lock()
        provider = self

        class Handler(BaseHTTPRequestHandler):
            """处理一次 chat.completions POST 请求。"""

            def log_message(self, format: str, *args: object) -> None:
                """静默 HTTP 访问日志。

                Args:
                    format: 原始日志格式串。
                    args: 日志参数。
                """
                return None

            def do_POST(self) -> None:
                """记录请求体后返回 SSE 分片，或按配置先挂起。"""
                length = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                with provider._lock:
                    provider.requests.append(body)
                    entry = provider.script.pop(0) if provider.script else ("你好", "stop")
                if provider.stall_seconds:
                    time.sleep(provider.stall_seconds)
                content, finish = entry
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                usage = {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
                size = provider.chunk_chars or len(content) or 1
                pieces = [content[index:index + size] for index in range(0, len(content), size)] or [""]
                for position, piece in enumerate(pieces):
                    last = position == len(pieces) - 1
                    self.wfile.write(_sse(_chunk(piece, finish if last else None, usage if last else None)))
                    self.wfile.flush()
                    if provider.gap_seconds and not last:
                        time.sleep(provider.gap_seconds)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        """停止本地监听线程。"""
        self.httpd.shutdown()
        self.httpd.server_close()


def _settings(provider: _FakeProvider, **overrides) -> Settings:
    """构造只指向本地假供应商的模型配置。

    Args:
        provider: 本地假供应商。
        overrides: 需要覆盖的配置字段。

    Returns:
        隔离了仓库 `.env` 的设置对象。
    """
    values = {
        "_env_file": None,
        "base_url": provider.url,
        "api_key": "primary-key",
        "model": "fake-model",
        "llm_timeout": 30,
        "llm_max_retries": 0,
        "llm_max_concurrency": 1,
        "llm_call_budget_seconds": 30.0,
        "llm_direct_connection": True,
        "llm_empty_retries": 1,
        "llm_max_tokens": 8192,
        "llm_output_cap": 8192,
        "bailian_api_key": "",
        "sensenova_overseas_api_key": "",
        "dots_api_key": "",
        "sensenova_cn_secondary_api_key": "",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def provider():
    """提供本地 OpenAI 兼容假供应商并在用例结束后关闭。"""
    fake = _FakeProvider()
    try:
        yield fake
    finally:
        fake.close()


def test_chat_stops_within_call_budget_when_endpoint_stalls(provider):
    """单端点长时间不响应时，调用按预算快速失败而不是等待固定网络超时。"""
    provider.stall_seconds = 5.0
    client = LLMClient(settings=_settings(provider, llm_timeout=30, llm_call_budget_seconds=1.5))
    started = time.monotonic()
    with pytest.raises(ModelDeadlineExceeded):
        client.chat("你好")
    assert time.monotonic() - started < 5.0


def test_call_budget_bounds_endpoint_chain(provider):
    """多个端点依次尝试时共享同一份调用预算，不在链路上成倍放大等待。"""
    provider.stall_seconds = 5.0
    client = LLMClient(settings=_settings(
        provider,
        llm_timeout=30,
        llm_call_budget_seconds=1.5,
        bailian_base_url=provider.url,
        bailian_api_key="bailian-key",
    ))
    started = time.monotonic()
    with pytest.raises(ModelDeadlineExceeded):
        client.chat("你好")
    assert time.monotonic() - started < 5.0
    assert provider.requests


def test_chat_uses_streaming_and_aggregates_usage(provider):
    """无增量回调时中间件仍走流式接口，并把正文与真实用量聚合成一次结果。"""
    client = LLMClient(settings=_settings(provider, llm_timeout=10))
    assert client.chat("你好") == "你好"
    assert provider.requests[0]["stream"] is True
    assert provider.requests[0]["stream_options"] == {"include_usage": True}
    assert client.last_route_events[-1]["completion_tokens"] == 2


def test_streaming_tolerates_long_generation_beyond_network_timeout(provider):
    """长生成只要分片间隔小于网络超时即可完成，不因总时长被判超时。"""
    provider.script = [("一二三四五六七八九十", "stop")]
    provider.chunk_chars = 2
    provider.gap_seconds = 0.4
    client = LLMClient(settings=_settings(provider, llm_timeout=1, llm_call_budget_seconds=10))
    assert client.chat("你好") == "一二三四五六七八九十"


def test_truncated_empty_output_retries_with_larger_budget(provider):
    """输出被截断且正文为空时在预算内重试一次，而不是直接判失败。"""
    provider.script = [("", "length"), ("恢复后的正文", "stop")]
    client = LLMClient(settings=_settings(provider, llm_empty_retries=1))
    assert client.chat("你好") == "恢复后的正文"
    assert len(provider.requests) == 2


def test_run_budget_bounds_chat_even_with_large_call_budget(provider):
    """运行截止时间优先于单次调用预算，到期后模型调用立即失败。"""
    provider.stall_seconds = 5.0
    client = LLMClient(settings=_settings(provider, llm_timeout=30, llm_call_budget_seconds=60))
    started = time.monotonic()
    with model_run_budget(1.0), pytest.raises(ModelDeadlineExceeded):
        client.chat("你好")
    assert time.monotonic() - started < 5.0
    assert remaining_run_seconds() is None