"""配置加载：信息源 + 兴趣权重。只用 JSON，标准库可解析。

复制 config.example.json 为 config.json 后按需修改；不配置也能用默认值运行。
密钥不要写进配置文件：LLM / YouTube 等密钥只从环境变量读取。
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 默认 RSS 订阅包：16 个官方源，2026-12-12 逐个实测可解析。
# 条目格式 {name, platform, url, kind}；kind=sitemap 走 sitemap 增量（Anthropic 无 RSS）。
DEFAULT_RSS_FEEDS: list[dict] = [
    {"name": "OpenAI", "platform": "OpenAI", "url": "https://openai.com/news/rss.xml"},
    {"name": "Google DeepMind", "platform": "Google DeepMind", "url": "https://deepmind.google/blog/rss.xml"},
    {"name": "Google AI Blog", "platform": "Google AI", "url": "https://blog.google/technology/ai/rss/"},
    {"name": "Microsoft Research", "platform": "Microsoft Research", "url": "https://microsoft.com/en-us/research/blog/feed/"},
    {"name": "Microsoft Azure", "platform": "Microsoft Azure", "url": "https://azure.microsoft.com/en-us/blog/feed/"},
    {"name": "LangChain", "platform": "LangChain", "url": "https://langchain.com/blog/rss.xml"},
    {"name": "Hugging Face", "platform": "Hugging Face", "url": "https://huggingface.co/blog/feed.xml"},
    {"name": "Meta Engineering", "platform": "Meta Engineering", "url": "https://engineering.fb.com/feed/"},
    {"name": "Spring", "platform": "Spring", "url": "https://spring.io/blog.atom"},
    {"name": "Kubernetes", "platform": "Kubernetes", "url": "https://kubernetes.io/feed.xml"},
    {"name": "GitHub Changelog", "platform": "GitHub", "url": "https://github.blog/changelog/feed/"},
    {"name": "量子位", "platform": "量子位", "url": "https://www.qbitai.com/feed"},
    {"name": "InfoQ 中文", "platform": "InfoQ 中文", "url": "https://www.infoq.cn/feed"},
    {"name": "掘金", "platform": "掘金", "url": "https://juejin.cn/rss"},
    {"name": "少数派", "platform": "少数派", "url": "https://sspai.com/feed"},
    {"name": "Anthropic", "platform": "Anthropic", "url": "https://www.anthropic.com/sitemap.xml", "kind": "sitemap"},
]

DEFAULT_CONFIG: dict = {
    "interests": {"AI": 1.0, "Agent": 1.0, "RAG": 0.9, "Python": 0.8, "Java": 0.8,
                  "Prompt": 0.7, "Eval": 0.7, "MCP": 0.8, "LLM": 0.9,
                  "Video": 0.6, "Project": 0.7, "Paper": 0.5},
    "sources": {
        "github": {"enabled": True, "query": "ai agent", "per_page": 20},
        "rss": {"enabled": True, "feeds": DEFAULT_RSS_FEEDS},
        "arxiv": {"enabled": True, "query": "cat:cs.AI OR cat:cs.CL", "max_results": 10},
        "hackernews": {"enabled": True, "query": "AI agent", "hits_per_page": 20},
        "v2ex": {"enabled": True},
        "reddit": {"enabled": True, "subreddits": ["MachineLearning", "programming"], "limit": 15},
        "video": {"enabled": True, "query": "AI Agent 教程", "max_results": 10},
        "favorites": {"enabled": True, "file": "data/favorites.json"},
        "huggingface": {"enabled": True, "papers_limit": 10, "models_limit": 10},
        "mcp_registry": {"enabled": True, "limit": 15},
        "producthunt": {"enabled": True, "limit": 15},
        "courses": {"enabled": True, "limit": 25, "sitemap_limit": 35,
                    "google_limit": 15, "check_liveness": True, "liveness_cap": 60},
        "jobs": {"enabled": True, "limit_per_source": 30},
        "certs": {"enabled": True},
        "github_releases": {"enabled": True, "per_repo": 2},
        "models": {"enabled": True, "openrouter_limit": 16, "ollama_limit": 16},
    },
    "database": "data/learning_router.db",
    "brief": {"top_n": 10},
    # 你已掌握的技能（技能名与雷达词典一致）：雷达据此算「我的技能差距」。
    # 改成你自己的真实技能；为空则不计算差距。
    "my_skills": ["Python", "Java", "Prompt"],
    # 个性化推荐画像：目标岗位与目标证书（代码，如 AI-103）。
    # 本地仪表盘/CLI profile init 会把画像存进数据库并优先于这里。
    "goal_role": "",
    "target_certs": [],
    # 技能自评：{技能: 不会|了解|熟练}，与行为证据融合校准掌握度。
    "self_ratings": {},
    "recommend": {"top_n": 6, "review_favorite_days": 7, "review_completed_days": 14},
    # 完整推荐路线：variant full 完整版 / fast 快速版；hours_per_week 每周可投入小时；
    # gap_threshold 雷达占比达到该值且未熟练的技能自动进路线目标。
    "route": {"variant": "full", "hours_per_week": 5, "gap_threshold": 0.15},
    # 规则过滤：rules.json 路径（相对项目根）；也可用内联 "rules": [...] 直接写规则。
    "rules_file": "rules.json",
    # 全文抓取：逐域最小间隔秒数（礼貌抓取，遵守 robots.txt）。
    "fulltext": {"min_interval_seconds": 1.0, "timeout_seconds": 12},
}


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None) -> dict:
    """加载配置：显式 path > 环境变量 LEARNING_ROUTER_CONFIG > ./config.json > 默认值。"""
    # 库层保持宽容：显式路径不存在时回退默认（CLI 层会对用户显式 --config 做人话报错）
    candidates = [path, os.environ.get("LEARNING_ROUTER_CONFIG"),
                  ROOT / "config.json", Path.cwd() / "config.json"]
    for cand in candidates:
        if cand and Path(cand).exists():
            try:
                data = json.loads(Path(cand).read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"配置文件不是合法 JSON：{cand}（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）。"
                    "对照 config.example.json 检查逗号和引号，或先移走该文件用内置默认运行。") from exc
            if not isinstance(data, dict):
                raise ValueError(f"配置文件顶层必须是 JSON 对象 {{...}}：{cand}")
            config = _merge(DEFAULT_CONFIG, data)
            # interests 是完整偏好表而非增量：用户写了就整体替换，
            # 这样删掉某个标签确实表示不再偏好它（与配置文档一致）。
            if "interests" in data:
                config["interests"] = data["interests"]
            return config
    return deepcopy(DEFAULT_CONFIG)


def my_skills(config: dict) -> list[str]:
    """用户已掌握技能（config.my_skills），供技能差距计算；写错类型时安全回退空。"""
    raw = (config or {}).get("my_skills") or []
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, list):
        return [str(s) for s in raw if str(s).strip()]
    return []


def _string_list(raw) -> list[str]:
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, list):
        return [str(s).strip() for s in raw if str(s).strip()]
    return []


def goal_role(config: dict) -> str:
    return str((config or {}).get("goal_role") or "").strip()


def target_certs(config: dict) -> list[str]:
    return _string_list((config or {}).get("target_certs"))


def self_ratings(config: dict) -> dict:
    raw = (config or {}).get("self_ratings") or {}
    if not isinstance(raw, dict):
        return {}
    aliases = {"none": "不会", "basic": "了解", "proficient": "熟练"}
    out = {}
    for skill, rating in raw.items():
        value = aliases.get(str(rating).strip().lower(), str(rating).strip())
        if value in ("不会", "了解", "熟练") and str(skill).strip():
            out[str(skill).strip()] = value
    return out


def config_profile(config: dict) -> dict:
    """配置文件里的画像默认值；数据库画像存在时由调用方覆盖。"""
    return {"role": goal_role(config), "my_skills": my_skills(config),
            "target_certs": target_certs(config), "self_ratings": self_ratings(config),
            "onboarded": False}


def resolve_profile(config: dict, store=None) -> dict:
    """合并画像：数据库画像（用户在仪表盘/CLI 明确设置）优先，配置兜底。"""
    profile = config_profile(config or {})
    if store is not None:
        try:
            saved = store.get_profile()
        except Exception:
            saved = {}
        if saved.get("onboarded") or saved.get("role") or saved.get("my_skills") \
                or saved.get("target_certs") or saved.get("self_ratings"):
            profile = {"role": saved.get("role", ""),
                       "my_skills": saved.get("my_skills") or [],
                       "target_certs": saved.get("target_certs") or [],
                       "self_ratings": saved.get("self_ratings") or {},
                       "onboarded": bool(saved.get("onboarded"))}
    return profile


def route_settings(config: dict) -> dict:
    """路线配置（variant/hours_per_week/gap_threshold），写错时安全回退默认。"""
    raw = (config or {}).get("route") or {}
    if not isinstance(raw, dict):
        raw = {}
    variant = str(raw.get("variant") or "full").strip().lower()
    if variant not in ("full", "fast"):
        variant = "full"
    try:
        hours = float(raw.get("hours_per_week") or 5)
    except (TypeError, ValueError):
        hours = 5.0
    hours = max(0.5, min(80.0, hours))
    try:
        threshold = float(raw.get("gap_threshold", 0.15))
    except (TypeError, ValueError):
        threshold = 0.15
    threshold = max(0.0, min(1.0, threshold))
    return {"variant": variant, "hours_per_week": hours, "gap_threshold": threshold}


def interest_list(config: dict) -> list[str]:
    raw = config.get("interests") or {}
    return [str(k) for k in raw] if isinstance(raw, (dict, list)) else []


def interest_weights(config: dict) -> dict[str, float]:
    raw = config.get("interests") or {}
    if isinstance(raw, list):  # 兼容 ["AI", "Python"] 写法
        return {str(k): 1.0 for k in raw}
    weights: dict[str, float] = {}
    for key, value in raw.items():
        try:
            weights[str(key)] = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            continue  # 写错的权重忽略，不让整个程序崩
    return weights
