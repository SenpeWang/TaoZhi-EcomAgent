"""附件对象存储层：MinIO 为主，本地私有目录为回退。

所有附件读写统一经此模块，业务语义约定：
- 对象键 = <tenant_id>/<blob_name>，桶内前缀即租户隔离；
- 非 boss 下载永远走应用侧脱敏流式输出，不适用预签名直链；
- 预签名 URL 只在审计落库后签发，短时效（默认 600 秒）。
"""

from __future__ import annotations

import io
import logging
import os
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from taozhi.config import load_config

_LOG = logging.getLogger(__name__)
_STORE_LOCK = threading.Lock()
_CACHED_STORE_KEY: tuple[Any, ...] | None = None
_CACHED_STORE: Any = None
_TRANSIENT_S3_CODES = frozenset(
    {
        "SlowDown",
        "InternalError",
        "ServiceUnavailable",
        "RequestTimeout",
        "InsufficientWriteQuorum",
        "XMinioStorageFull",
        "IncompleteBody",
        "SlowDownWrite",
        "SlowDownRead",
    }
)


def _is_transient_minio_error(exc: BaseException) -> bool:
    """判定 MinIO 异常是否为可重试的瞬态网络/存储 5xx 故障。

    Args:
        exc: 捕获到的异常对象。

    Returns:
        属于瞬态 5xx、写仲裁暂缺或传输层异常时返回 True，4xx 鉴权或不存在类错误返回 False。
    """
    from minio.error import S3Error
    from urllib3.exceptions import HTTPError

    if isinstance(exc, S3Error):
        status = (
            getattr(getattr(exc, "response", None), "status", None)
            or getattr(exc, "status", None)
            or 0
        )
        return exc.code in _TRANSIENT_S3_CODES or status >= 500
    return isinstance(exc, (HTTPError, OSError, TimeoutError))


class LocalBlobStore:
    """回退实现：沿用 data/private/<mode>/<tenant>/ 目录。"""

    def __init__(self, cfg):
        self.cfg = cfg

    def _path(self, tenant_id: str, name: str) -> Path:
        """解析租户私有目录下的安全附件路径，拦截任意目录穿越或符号链接逃逸。"""
        clean_tenant = str(tenant_id or "").strip()
        if (
            not clean_tenant
            or "/" in clean_tenant
            or "\\" in clean_tenant
            or clean_tenant in (".", "..")
        ):
            raise ValueError(f"非法租户存储标识：{tenant_id}")
        raw_name = str(name or "").strip()
        if not raw_name or Path(raw_name).is_absolute():
            raise ValueError(f"非法附件相对路径：{name}")
        base = self.cfg.private_dir.resolve()
        folder = (base / clean_tenant).resolve()
        if not folder.is_relative_to(base):
            raise ValueError(f"租户存储目录越界：{tenant_id}")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = (folder / raw_name).resolve()
        if not target.is_relative_to(folder):
            raise ValueError(f"附件路径越界：{name}")
        return target

    def put_blob(self, tenant_id, name, data: bytes):
        """把字节写入本地私有目录，并收紧为仅属主可读写。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。
            data: 附件字节内容。
        """
        path = self._path(tenant_id, name)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o600)

    def remove_blob(self, tenant_id, name):
        """删除本地附件文件；文件不存在时忽略。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。
        """
        self._path(tenant_id, name).unlink(missing_ok=True)

    def open_blob(self, tenant_id, name) -> bytes:
        """读取本地附件字节。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。

        Returns:
            附件字节内容。

        Raises:
            FileNotFoundError: 附件不存在时抛出。
        """
        path = self._path(tenant_id, name)
        if not path.is_file():
            raise FileNotFoundError(name)
        return path.read_bytes()

    def presign_url(self, tenant_id, name, ttl=None):
        """本地磁盘存储不提供直链，返回 None 由下载接口回退文件流。"""
        return None


class MinioBlobStore:
    """基于 MinIO 对象存储的租户隔离附件存储实现。"""

    _retry_attempts = 3
    _retry_base_wait = 0.5
    _retry_max_wait = 3.0

    def __init__(self, cfg):
        import certifi
        import urllib3
        from minio import Minio
        from minio.error import S3Error
        from minio.versioningconfig import ENABLED, VersioningConfig

        self.cfg = cfg
        secure = getattr(cfg, "minio_secure", True)
        pool_kwargs = {
            "timeout": urllib3.Timeout(connect=5.0, read=60.0),
            "maxsize": 10,
            "retries": urllib3.Retry(total=0, connect=0, read=0, status=0),
            "cert_reqs": "CERT_REQUIRED" if secure else "CERT_NONE",
        }
        if secure:
            pool_kwargs["ca_certs"] = os.environ.get("SSL_CERT_FILE") or certifi.where()
        self.client = Minio(
            cfg.minio_endpoint,
            cfg.minio_access_key,
            cfg.minio_secret_key,
            secure=secure,
            http_client=urllib3.PoolManager(**pool_kwargs),
        )
        self._public_client = None
        if not self._run_with_retry(
            "bucket_exists", lambda: self.client.bucket_exists(cfg.minio_bucket)
        ):
            try:
                self._run_with_retry(
                    "make_bucket", lambda: self.client.make_bucket(cfg.minio_bucket)
                )
            except S3Error as exc:
                if exc.code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                    raise
            self._run_with_retry(
                "set_bucket_versioning",
                lambda: self.client.set_bucket_versioning(
                    cfg.minio_bucket, VersioningConfig(ENABLED)
                ),
            )

    def _run_with_retry(self, operation: str, fn):
        """使用 tenacity 对 MinIO 瞬态错误执行指数退避重试。

        Args:
            operation: 当前存储操作名称，用于告警日志。
            fn: 无参可调用对象；重试时会被重新调用。

        Returns:
            操作返回值。
        """

        def _log_retry(retry_state) -> None:
            """记录重试前的瞬态异常信息。"""
            exc = retry_state.outcome.exception() if retry_state.outcome else None
            _LOG.warning(
                "MinIO %s 瞬态故障，准备第 %s 次重试（%s: %s）",
                operation,
                retry_state.attempt_number + 1,
                type(exc).__name__ if exc else "UnknownError",
                exc,
            )

        retrying = Retrying(
            stop=stop_after_attempt(self._retry_attempts),
            wait=wait_exponential(
                multiplier=self._retry_base_wait,
                min=self._retry_base_wait,
                max=self._retry_max_wait,
            ),
            retry=retry_if_exception(_is_transient_minio_error),
            before_sleep=_log_retry,
            reraise=True,
        )
        return retrying(fn)

    def _key(self, tenant_id, name):
        """拼接桶内对象键：租户编号即隔离前缀。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。

        Returns:
            桶内对象键。
        """
        return f"{tenant_id}/{name}"

    def put_blob(self, tenant_id, name, data: bytes):
        """把字节写入 MinIO 桶，遇到瞬态 503/写仲裁异常自动指数退避重试。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。
            data: 附件字节内容。
        """
        key = self._key(tenant_id, name)
        self._run_with_retry(
            "put_blob",
            lambda: self.client.put_object(self.cfg.minio_bucket, key, io.BytesIO(data), len(data)),
        )

    def remove_blob(self, tenant_id, name):
        """删除 MinIO 对象；对象本就不存在时忽略。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。
        """
        from minio.error import S3Error

        key = self._key(tenant_id, name)
        try:
            self._run_with_retry(
                "remove_blob",
                lambda: self.client.remove_object(self.cfg.minio_bucket, key),
            )
        except S3Error as exc:
            if exc.code not in {"NoSuchKey", "NoSuchObject"}:
                _LOG.warning("附件对象清理失败（错误码=%s）", exc.code)
                raise

    def open_blob(self, tenant_id, name) -> bytes:
        """读取 MinIO 对象字节后关闭响应，遇到瞬态故障自动重试。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。

        Returns:
            附件字节内容。
        """
        key = self._key(tenant_id, name)

        def _read_once() -> bytes:
            """单次拉取对象并确保底层连接释放。"""
            resp = self.client.get_object(self.cfg.minio_bucket, key)
            try:
                return resp.read()
            finally:
                resp.close()
                resp.release_conn()

        return self._run_with_retry("open_blob", _read_once)

    def _presign_client(self):
        """按公开端点构造仅用于离线签名的 MinIO 客户端，避免向公网端点探测 region。"""
        public = str(getattr(self.cfg, "minio_public_endpoint", "") or "").strip()
        if not public:
            return self.client
        if self._public_client is not None:
            return self._public_client
        from minio import Minio

        parsed = urlparse(public if "://" in public else f"//{public}")
        endpoint = parsed.netloc or public
        if parsed.scheme in ("http", "https"):
            secure = parsed.scheme == "https"
        else:
            secure = getattr(self.cfg, "minio_secure", True)
        region = self.client._get_region(self.cfg.minio_bucket)
        self._public_client = Minio(
            endpoint,
            self.cfg.minio_access_key,
            self.cfg.minio_secret_key,
            secure=secure,
            region=region,
        )
        return self._public_client

    def presign_url(self, tenant_id, name, ttl=None):
        """签发短时效的附件下载直链，配置公开端点时使用公开域名签名。

        Args:
            tenant_id: 租户编号。
            name: 附件相对路径。
            ttl: 有效期秒数；缺省使用配置值。

        Returns:
            预签名 GET URL。
        """
        from datetime import timedelta

        return self._presign_client().presigned_get_object(
            self.cfg.minio_bucket,
            self._key(tenant_id, name),
            expires=timedelta(seconds=ttl or self.cfg.presign_ttl),
        )


def get_blob_store():
    """按配置返回缓存的单例对象存储客户端；生产模式开启 MinIO 时故障快速报错。"""
    global _CACHED_STORE_KEY, _CACHED_STORE
    cfg = load_config()
    key = (
        cfg.mode,
        bool(cfg.minio_enabled),
        cfg.minio_endpoint,
        str(getattr(cfg, "minio_public_endpoint", "") or "").strip(),
        cfg.minio_bucket,
        bool(cfg.minio_secure),
        str(cfg.private_dir),
    )
    with _STORE_LOCK:
        if _CACHED_STORE is not None and _CACHED_STORE_KEY == key:
            return _CACHED_STORE
        if cfg.minio_enabled:
            try:
                store = MinioBlobStore(cfg)
            except Exception as exc:
                if cfg.mode == "production":
                    raise
                _LOG.warning(
                    "MinIO 不可用，测试模式回退本地目录（异常类型=%s）", type(exc).__name__
                )
                store = LocalBlobStore(cfg)
        else:
            store = LocalBlobStore(cfg)
        _CACHED_STORE = store
        _CACHED_STORE_KEY = key
        return store
