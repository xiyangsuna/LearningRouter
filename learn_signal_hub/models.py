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


# 全平台八类信息（item_type）：资讯/论文/项目/课程/证书/岗位/工具模型/视频
ITEM_TYPES = ("news", "paper", "project", "course", "cert", "job", "tool", "video")
ITEM_TYPE_LABELS = {"news": "资讯", "paper": "论文", "project": "项目", "course": "课程",
                    "cert": "证书", "job": "岗位", "tool": "工具/模型", "video": "视频"}
_SOURCE_TYPE_TO_ITEM_TYPE = {
    "article": "news", "discussion": "news", "paper": "paper", "project": "project",
    "course": "course", "cert": "cert", "job": "job", "tool": "tool", "model": "tool",
    "release": "tool", "video": "video",
}
# 采集器名 → 默认展示平台（条目可显式覆盖，如 RSS 包/视频双平台）
PLATFORM_BY_SOURCE = {
    "github": "GitHub", "github_releases": "GitHub", "rss": "RSS", "arxiv": "arXiv",
    "hackernews": "Hacker News", "v2ex": "V2EX", "reddit": "Reddit",
    "youtube": "YouTube", "bilibili": "Bilibili", "video": "视频平台",
    "huggingface": "Hugging Face", "mcp_registry": "MCP 注册表",
    "producthunt": "Product Hunt", "courses": "课程平台", "jobs": "岗位平台",
    "certs": "证书目录", "favorites": "个人收藏",
}
# 技能词典（tags 的技能子集；对齐求职方向：Agent/RAG/Prompt/Java/FDE/评测/Python/前端/后端/数据/安全）
SKILL_TAXONOMY = (
    "AI", "LLM", "Agent", "MCP", "RAG", "Prompt", "Eval", "Python", "Java",
    "Frontend", "Backend", "Data", "DevOps", "Security", "FDE", "Mobile",
    "Math", "English", "Project", "Paper", "Course", "Video",
    # v1.6 分类兜底类（非可学技能，推荐掌握度里按噪声排除）：
    # Tool 工具产品、Career 岗位/职场、Discussion 社区讨论
    "Tool", "Career", "Discussion",
)


def item_type_for(source_type: str = "", source: str = "") -> str:
    """由 source_type（优先）或 source 推导八类 item_type。"""
    if source_type in _SOURCE_TYPE_TO_ITEM_TYPE:
        return _SOURCE_TYPE_TO_ITEM_TYPE[source_type]
    return _SOURCE_TYPE_TO_ITEM_TYPE.get(source, "news")


def platform_for(source: str = "") -> str:
    """由 source 推导展示用平台名。"""
    return PLATFORM_BY_SOURCE.get(source, source or "")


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
    platform: str = ""               # 展示平台，如 GitHub / 量子位 / Microsoft Learn
    item_type: str = ""              # 八类之一；为空时由 source_type 推导
    skills: list[str] = field(default_factory=list)      # 命中的技能词典条目
    job_skills: list[str] = field(default_factory=list)  # 岗位条目抽取的技能需求

    def __post_init__(self):
        if not self.platform:
            self.platform = PLATFORM_BY_SOURCE.get(self.source, self.source)
        if self.item_type not in ITEM_TYPES:
            self.item_type = _SOURCE_TYPE_TO_ITEM_TYPE.get(self.source_type, "news")
        if not self.skills:
            self.skills = [t for t in self.tags if t in SKILL_TAXONOMY]
        for skill in self.job_skills:
            if skill not in self.skills:
                self.skills.append(skill)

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
