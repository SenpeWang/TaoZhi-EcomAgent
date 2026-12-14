"""公网 URL 与 SSRF 安全边界校验纯领域规则（零网络 I/O 发包，仅做语法与解析地址判定）。"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from taozhi.domain.errors import Denied

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_ALLOWED_PORTS = frozenset({None, 80, 443})
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".arpa")


def _is_public_ip(ip_str: str) -> bool:
    """判断单个 IPv4/IPv6 地址是否属于严格公网可路由段。"""
    ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
    return (
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def _resolve_ips(url: str) -> tuple[str, list[str]]:
    """校验 URL 语法、控制字符、端口与用户凭据并返回规范化 URL 及全部解析 IP。"""
    raw_input = str(url or "")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_input):
        raise Denied("目标链接被安全策略拦截：禁止包含控制字符", "SSRF_BLOCKED", 403)
    raw = raw_input.strip()
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise Denied("仅允许访问公网 HTTP/HTTPS 网页链接", "SSRF_BLOCKED", 403)
    if parsed.username is not None or parsed.password is not None:
        raise Denied("目标链接被安全策略拦截：禁止携带 URL 凭据片段", "SSRF_BLOCKED", 403)
    try:
        port = parsed.port
    except ValueError as exc:
        raise Denied(f"目标链接端口非法：{exc}", "SSRF_BLOCKED", 403) from exc
    if port not in _ALLOWED_PORTS:
        raise Denied("目标链接被安全策略拦截：仅允许标准 80/443 端口", "SSRF_BLOCKED", 403)

    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        raise Denied("目标链接被安全策略拦截：禁止访问本地或内网域名", "SSRF_BLOCKED", 403)

    try:
        ip_literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if not _is_public_ip(str(ip_literal)):
            raise Denied("目标链接被安全策略拦截：禁止访问内网或保留 IP", "SSRF_BLOCKED", 403)
        return raw, [str(ip_literal)]

    target_port = port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, target_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise Denied(f"目标域名解析失败：{exc}", "SSRF_DNS_FAILED", 400) from exc

    resolved_ips = sorted({item[4][0] for item in infos if item and item[4]})
    return raw, resolved_ips


def resolve_public_http_target(url: str) -> tuple[str, str]:
    """校验目标 URL 并返回标准 URL 与用于固定连接的已校验 IP。"""
    raw, resolved_ips = _resolve_ips(url)
    public_ips = [ip_s for ip_s in resolved_ips if _is_public_ip(ip_s)]
    if not public_ips:
        raise Denied("目标链接被安全策略拦截：域名解析未包含公网地址", "SSRF_BLOCKED", 403)
    public_ips.sort(key=lambda item: (":" in item, item))
    return raw, public_ips[0]


def resolve_all_public_ips(url: str) -> tuple[str, tuple[str, ...]]:
    """要求目标域名解析出的全部 IP 均为严格公网地址（用于禁止混合记录走代理重绑定）。"""
    raw, resolved_ips = _resolve_ips(url)
    if not resolved_ips or any(not _is_public_ip(ip_s) for ip_s in resolved_ips):
        raise Denied(
            "目标链接被安全策略拦截：域名包含非公网解析记录，禁止经代理转发", "SSRF_BLOCKED", 403
        )
    resolved_ips.sort(key=lambda item: (":" in item, item))
    return raw, tuple(resolved_ips)


def validate_public_http_url(url: str) -> str:
    """校验目标 URL 并返回标准 URL；需要固定连接时使用 :func:`resolve_public_http_target`。"""
    return resolve_public_http_target(url)[0]
