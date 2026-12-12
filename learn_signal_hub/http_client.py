"""统一的联网请求 helper：超时、有限重试、响应大小上限、协议校验。

所有采集器和 LLM 摘要都走这里，避免各处裸 urlopen 出现：
- 无响应大小上限，被超大响应撑爆内存
- file:// 等非 http(s) 协议被当成信息源读取本地文件
- 瞬时网络抖动一次失败就整源降级
只用标准库。
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

MAX_BYTES = 5 * 1024 * 1024  # 单次响应上限 5MB，足够 RSS/API JSON
_RETRYABLE_HTTP = {502, 503, 504}


def validate_http_url(url: str) -> str:
    """只允许 http/https，避免 file://、ftp:// 等被当作信息源。"""
    scheme = urlparse(str(url or "")).scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"只支持 http/https 地址：{url!r}")
    return url


def fetch_bytes(url: str, headers: dict | None = None, timeout: int = 15,
                data: bytes | None = None, max_bytes: int = MAX_BYTES,
                retries: int = 1) -> bytes:
    """GET（或带 data 的 POST）并返回响应体。

    瞬时失败（连接错误、超时、502/503/504）重试 retries 次；
    403/404/429 等不重试，避免加重限流。响应超过 max_bytes 直接报错。
    """
    validate_http_url(url)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ValueError(f"响应超过大小上限 {max_bytes} 字节：{url}")
            return body
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code not in _RETRYABLE_HTTP or attempt >= retries:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_exc = exc
            if attempt >= retries:
                raise
        time.sleep(0.5 * (attempt + 1))
    raise last_exc  # pragma: no cover - 循环内必然 return 或 raise


def fetch_text(url: str, headers: dict | None = None, timeout: int = 15,
               **kwargs) -> str:
    return fetch_bytes(url, headers=headers, timeout=timeout, **kwargs).decode(
        "utf-8", errors="ignore")
