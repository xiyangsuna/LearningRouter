"""信息采集器注册表：GitHub / RSS / arXiv / Hacker News / V2EX / Reddit / 视频 / 个人收藏。

collect_all() 按配置逐个采集，单个信息源失败不影响其他源；
sample=True 时全部用离线样例，保证零联网可验证。
"""
from __future__ import annotations

from pathlib import Path

from ..models import LearningItem
from . import arxiv, favorites, github_trending, hackernews, reddit, rss_aggregator, v2ex, video
from .rss_aggregator import dedup_items

ROOT = Path(__file__).resolve().parents[2]
SOURCE_NAMES = ["github", "rss", "arxiv", "hackernews", "v2ex", "reddit", "video", "favorites"]


def _sample(source: str) -> list[LearningItem]:
    if source == "github":
        return github_trending.sample_items()
    if source == "rss":
        sample = ROOT / "sample_data" / "sample_rss.xml"
        return rss_aggregator.parse_feed(sample.read_text(encoding="utf-8"), source="sample_rss")
    return {"arxiv": arxiv.sample_items, "hackernews": hackernews.sample_items,
            "v2ex": v2ex.sample_items, "reddit": reddit.sample_items,
            "video": video.sample_items, "favorites": favorites.sample_items}[source]()


def _int_cfg(cfg: dict, key: str, default: int) -> int:
    try:
        return int(cfg.get(key, default))
    except (TypeError, ValueError):
        return default


def collect_source(source: str, config: dict | None = None,
                   sample: bool = False) -> list[LearningItem]:
    cfg = ((config or {}).get("sources") or {}).get(source, {})
    if sample:
        return _sample(source)
    if source == "github":
        return github_trending.fetch_trending(cfg.get("query", "ai agent"),
                                              _int_cfg(cfg, "per_page", 20))
    if source == "rss":
        feeds = cfg.get("feeds", [])
        if isinstance(feeds, str):  # 配置里写成单个字符串时按一个源处理
            feeds = [feeds]
        items: list[LearningItem] = []
        errors: list[str] = []
        for feed in feeds or []:
            try:  # 单个 feed 失败不丢掉其他 feed 的结果
                items += rss_aggregator.fetch_feed(feed)
            except Exception as exc:
                errors.append(f"{feed}: {exc}")
        if not items and errors:
            raise RuntimeError("；".join(errors))
        return items
    if source == "arxiv":
        return arxiv.fetch_arxiv(cfg.get("query", "cat:cs.AI"), _int_cfg(cfg, "max_results", 10))
    if source == "hackernews":
        return hackernews.fetch_hackernews(cfg.get("query", "AI agent"),
                                           _int_cfg(cfg, "hits_per_page", 20))
    if source == "v2ex":
        return v2ex.fetch_v2ex()
    if source == "reddit":
        return reddit.fetch_reddit(cfg.get("subreddits"), _int_cfg(cfg, "limit", 15))
    if source == "video":
        return video.fetch_video(cfg.get("query", "AI Agent 教程"), _int_cfg(cfg, "max_results", 10))
    if source == "favorites":
        path = Path(cfg.get("file", "data/favorites.json"))
        if not path.is_absolute():
            path = ROOT / path
        return favorites.list_favorites(path)
    raise ValueError(f"未知信息源：{source}，可选 {SOURCE_NAMES}")


def collect_all(config: dict | None = None, sources: list[str] | None = None,
                sample: bool = False) -> tuple[list[LearningItem], dict[str, str]]:
    """采集全部（或指定）信息源并去重。返回 (条目, {信息源: 错误信息})。"""
    config = config or {}
    wanted = sources or [s for s in SOURCE_NAMES
                         if ((config.get("sources") or {}).get(s, {}) or {}).get("enabled", True)]
    items: list[LearningItem] = []
    errors: dict[str, str] = {}
    for source in wanted:
        if source not in SOURCE_NAMES:
            errors[str(source)] = f"未知信息源，可选 {SOURCE_NAMES}"
            continue
        try:
            items += collect_source(source, config, sample=sample)
        except Exception as exc:  # 单源失败降级为样例（联网模式）或记录错误
            errors[source] = str(exc)
            if not sample:
                try:
                    items += _sample(source)
                except Exception:
                    pass
    return dedup_items(items), errors
