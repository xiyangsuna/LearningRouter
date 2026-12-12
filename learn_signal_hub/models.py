"""核心数据模型：一条学习信号。"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


_TRACKING_PARAMS = {"ref", "spm", "fbclid", "gclid", "dclid", "igshid",
                    "mc_cid", "mc_eid", "yclid", "_ga"}


def is_safe_http_url(url: str) -> bool:
    """只把 http/https 当作可点击链接；javascript:/data: 等一律不安全。"""
    try:
        parsed = urlparse(str(url or "").strip())
    except ValueError:
        return False
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def safe_float(value, default: float = 0.0) -> float:
    """把外部 API 的热度字段安全转 float：字符串/None/NaN/Inf 都不崩。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def normalize_url(url: str) -> str:
    """规范化 URL，用于去重：去跟踪参数/fragment/账号密码/默认端口，参数排序。"""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    query = sorted(
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS)
    path = re.sub(r"/+$", "", parsed.path) or "/"
    # netloc 只保留 host[:port]：去掉 user:pass@，避免把凭据存进库/公网数据
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:  # 端口写错的 URL 不让去重崩掉
        port = None
    scheme = parsed.scheme.lower()
    if port and not (scheme == "https" and port == 443) and not (scheme == "http" and port == 80):
        host = f"{host}:{port}"
    if not host:  # 非标准 URL（如相对路径）退回原 netloc 小写
        host = parsed.netloc.lower()
    return urlunparse((scheme, host, path, "", urlencode(query), ""))


@dataclass
class LearningItem:
    """聚合进来的一条学习信息，来自 GitHub / RSS / 论文 / 视频等。"""

    title: str
    url: str
    source: str = "unknown"          # 来源名，如 github / rss / arxiv
    source_type: str = "article"     # project / article / paper / video / discussion / course
    summary: str = ""
    author: str = ""
    tags: list[str] = field(default_factory=list)
    published_at: str = ""           # ISO 8601 字符串，可为空
    heat: float = 0.0                # 热度：stars / 点赞 / 播放等原始数值
    extra: dict = field(default_factory=dict)

    @property
    def normalized_url(self) -> str:
        return normalize_url(self.url)

    @property
    def content_hash(self) -> str:
        raw = f"{self.normalized_url}|{self.title.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    @property
    def id(self) -> str:
        return self.content_hash

    def published_dt(self) -> datetime | None:
        if not self.published_at:
            return None
        text = self.published_at.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["id"] = self.id
        data["normalized_url"] = self.normalized_url
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "LearningItem":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})
