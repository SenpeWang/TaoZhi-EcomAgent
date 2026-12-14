"""公网抓取的 DNS 固定传输与安全流式 HTTP 客户端。

连接固定到已校验 IP，URL 仍保留主机名以维持 TLS 校验；
逐跳校验重定向与公网目标，流式读取并施加字节上限和取消检查。
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

from taozhi.domain.url_guard import resolve_public_http_target

_DEFAULT_ACCEPT_TYPES = frozenset(
    {
        "text/html",
        "text/plain",
        "application/xhtml+xml",
        "application/json",
        "application/xml",
        "text/xml",
    }
)


class _PinnedBackend(httpcore.SyncBackend):
    """把指定主机名的 TCP 连接固定到已校验 IP，其余主机保持原样。"""

    def __init__(self, host: str, ip: str) -> None:
        self._host = host.lower().rstrip(".")
        self._ip = ip

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        """连接已固定的目标 IP，TLS SNI 与证书校验仍使用原主机名。"""
        target = self._ip if str(host).lower().rstrip(".") == self._host else host
        return super().connect_tcp(
            target,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class _ResponseStream(httpx.SyncByteStream):
    """把 httpcore 的响应流适配为 httpx 同步字节流。"""

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def __iter__(self):
        yield from self._stream

    def close(self) -> None:
        """关闭底层响应流；底层不支持关闭时忽略。"""
        close = getattr(self._stream, "close", None)
        if close is not None:
            close()


class PinnedTransport(httpx.BaseTransport):
    """为一个主机名固定解析 IP 的 httpx 传输层；重定向需按新目标重建。"""

    def __init__(self, host: str, ip: str) -> None:
        self._pool = httpcore.ConnectionPool(network_backend=_PinnedBackend(host, ip))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """把 httpx 请求转交 httpcore，并包装返回流。"""
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.scheme.encode(),
                host=request.url.host.encode(),
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        core_response = self._pool.handle_request(core_request)
        return httpx.Response(
            status_code=core_response.status,
            headers=core_response.headers,
            stream=_ResponseStream(core_response.stream),
            extensions=core_response.extensions,
        )

    def close(self) -> None:
        """关闭底层连接池。"""
        self._pool.close()


@dataclass(frozen=True)
class SafeHttpResponse:
    """安全直连抓取后的响应快照。"""

    url: str
    status_code: int
    text: str
    headers: dict[str, str]
    error_code: str = ""
    error_message: str = ""


def _content_type_allowed(value: str, allowed_types: frozenset[str]) -> bool:
    """校验响应媒体类型是否在文本白名单内。"""
    media_type = value.split(";", 1)[0].strip().lower()
    return not media_type or media_type in allowed_types


def safe_http_get(
    url: str,
    *,
    timeout: float = 10.0,
    max_bytes: int = 2 * 1024 * 1024,
    max_redirects: int = 3,
    headers: Mapping[str, str] | None = None,
    allowed_content_types: frozenset[str] = _DEFAULT_ACCEPT_TYPES,
    cancel_check: Any = None,
) -> SafeHttpResponse:
    """逐跳执行 SSRF 校验与 DNS 固定连接的流式安全 GET 请求。"""
    current_url = str(url or "").strip()
    deadline = time.monotonic() + max(0.5, float(timeout))
    req_headers = dict(headers or {})

    for _ in range(max_redirects + 1):
        if cancel_check is not None:
            cancel_check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("抓取超时")
        current_url, target_ip = resolve_public_http_target(current_url)
        host = urlsplit(current_url).hostname or ""
        transport = PinnedTransport(host, target_ip)
        try:
            with httpx.Client(
                transport=transport,
                headers=req_headers,
                timeout=max(0.5, remaining),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                with client.stream("GET", current_url) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location", "")
                        if not location:
                            return SafeHttpResponse(
                                url=current_url,
                                status_code=response.status_code,
                                text="",
                                headers=dict(response.headers),
                                error_code="REDIRECT_MISSING",
                                error_message="重定向缺少目标地址",
                            )
                        current_url = urljoin(current_url, location)
                        continue

                    if response.status_code != 200:
                        return SafeHttpResponse(
                            url=current_url,
                            status_code=response.status_code,
                            text="",
                            headers=dict(response.headers),
                            error_code="HTTP_ERROR",
                            error_message=f"HTTP {response.status_code}",
                        )

                    if not _content_type_allowed(
                        response.headers.get("content-type", ""), allowed_content_types
                    ):
                        return SafeHttpResponse(
                            url=current_url,
                            status_code=response.status_code,
                            text="",
                            headers=dict(response.headers),
                            error_code="CONTENT_TYPE",
                            error_message="目标返回非文本内容",
                        )

                    raw_length = response.headers.get("content-length", "")
                    if raw_length.isdigit() and int(raw_length) > max_bytes:
                        return SafeHttpResponse(
                            url=current_url,
                            status_code=response.status_code,
                            text="",
                            headers=dict(response.headers),
                            error_code="RESPONSE_TOO_LARGE",
                            error_message="响应体超过大小上限",
                        )

                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        if cancel_check is not None:
                            cancel_check()
                        if time.monotonic() >= deadline:
                            raise TimeoutError("读取响应体超时")
                        total += len(chunk)
                        if total > max_bytes:
                            return SafeHttpResponse(
                                url=current_url,
                                status_code=response.status_code,
                                text="",
                                headers=dict(response.headers),
                                error_code="RESPONSE_TOO_LARGE",
                                error_message="响应体超过大小上限",
                            )
                        chunks.append(chunk)

                    encoding = response.encoding or "utf-8"
                    text = b"".join(chunks).decode(encoding, errors="replace")
                    return SafeHttpResponse(
                        url=current_url,
                        status_code=response.status_code,
                        text=text,
                        headers=dict(response.headers),
                    )
        finally:
            transport.close()

    return SafeHttpResponse(
        url=current_url,
        status_code=310,
        text="",
        headers={},
        error_code="REDIRECT_LIMIT",
        error_message="重定向次数超过安全上限",
    )
