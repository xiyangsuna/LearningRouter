"""核心数据模型：一条学习信号。"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


def normalize_url(url: str) -> str:
    """规范化 URL，用于去重：去掉跟踪参数、fragment，统一小写域名。"""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    # 去掉常见跟踪参数
    drop = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref", "spm"}
    query = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in drop]
    path = re.sub(r"/+$", "", parsed.path) or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", urlencode(query), ""))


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
        text = self.published_at.replace("Z", "+00:00")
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
