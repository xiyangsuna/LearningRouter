"""信息采集器注册表：全平台 16 个采集通道。

原有 8 通道：GitHub / RSS / arXiv / Hacker News / V2EX / Reddit / 视频 / 个人收藏。
全平台扩展新增 8 通道：Hugging Face / MCP 注册表 / Product Hunt / 课程目录 /
岗位信号 / 证书目录 / GitHub Releases / RSS 默认订阅包（rss 通道升级）。

collect_all() 按配置逐个采集，单个信息源失败降级为离线样例并记录错误，
不影响其他源；sample=True 时全部用离线样例，保证零联网可验证。
"""
from __future__ import annotations

from pathlib import Path

from ..models import LearningItem
from . import (arxiv, certs, courses, favorites, github_releases, github_trending,
               hackernews, huggingface, jobs, mcp_registry, models_catalog,
               producthunt, reddit, rss_aggregator, v2ex, video)
from .rss_aggregator import dedup_items

ROOT = Path(__file__).resolve().parents[2]
SOURCE_NAMES = ["github", "rss", "arxiv", "hackernews", "v2ex", "reddit", "video",
                "favorites", "huggingface", "mcp_registry", "producthunt",
                "courses", "jobs", "certs", "github_releases", "models"]
# 公网可见来源（个人收藏永远不进公网数据）
PUBLIC_SOURCE_NAMES = [s for s in SOURCE_NAMES if s != "favorites"]


def _sample(source: str) -> list[LearningItem]:
    if source == "github":
        return github_trending.sample_items()
    if source == "rss":
        sample = ROOT / "sample_data" / "sample_rss.xml"
        return rss_aggregator.parse_feed(sample.read_text(encoding="utf-8"), source="sample_rss")
    return {"arxiv": arxiv.sample_items, "hackernews": hackernews.sample_items,
            "v2ex": v2ex.sample_items, "reddit": reddit.sample_items,
            "video": video.sample_items, "favorites": favorites.sample_items,
            "huggingface": huggingface.sample_items,
            "mcp_registry": mcp_registry.sample_items,
            "producthunt": producthunt.sample_items,
            "courses": courses.sample_items, "jobs": jobs.sample_items,
            "certs": certs.sample_items,
            "github_releases": github_releases.sample_items,
            "models": models_catalog.sample_items}[source]()


def _int_cfg(cfg: dict, key: str, default: int) -> int:
    try:
        return int(cfg.get(key, default))
    except (TypeError, ValueError):
        return default


def _collect_rss(cfg: dict) -> list[LearningItem]:
    feeds = cfg.get("feeds", [])
    if isinstance(feeds, (str, dict)):
        feeds = [feeds]
    jobs = []
    for feed in feeds or []:
        if isinstance(feed, dict):
            url = str(feed.get("url") or "")
            platform = str(feed.get("platform") or feed.get("name") or "")
            kind = str(feed.get("kind") or "rss")
            source = f"rss:{feed.get('name') or platform or url}"
        else:
            url, platform, kind, source = str(feed), "", "rss", str(feed)
        if url:
            jobs.append((url, platform, kind, source))
    items: list[LearningItem] = []
    errors: list[str] = []

    def _one(job):
        url, platform, kind, source = job
        return rss_aggregator.fetch_feed(url, platform=platform, kind=kind, source=source)

    # 并发抓取：单个慢 feed 不拖住整轮采集（串行时 16 个 feed 最坏要数分钟）
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(_one, job): job for job in jobs}
        for future, job in futures.items():
            try:  # 单个 feed 失败不丢掉其他 feed 的结果
                items += future.result()
            except Exception as exc:
                errors.append(f"{job[3]}: {exc}")
    if not items and errors:
        raise RuntimeError("；".join(errors))
    return items


def collect_source(source: str, config: dict | None = None,
                   sample: bool = False) -> list[LearningItem]:
    cfg = ((config or {}).get("sources") or {}).get(source, {})
    if sample:
        return _sample(source)
    if source == "github":
        return github_trending.fetch_trending(cfg.get("query", "ai agent"),
                                              _int_cfg(cfg, "per_page", 20))
    if source == "rss":
        return _collect_rss(cfg)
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
        channels = cfg.get("youtube_channels")
        return video.fetch_video(cfg.get("query", "AI Agent 教程"),
                                 _int_cfg(cfg, "max_results", 10),
                                 channels=channels if isinstance(channels, list) else None)
    if source == "favorites":
        path = Path(cfg.get("file", "data/favorites.json"))
        if not path.is_absolute():
            path = ROOT / path
        return favorites.list_favorites(path)
    if source == "huggingface":
        return huggingface.fetch_huggingface(_int_cfg(cfg, "papers_limit", 10),
                                             _int_cfg(cfg, "models_limit", 10))
    if source == "mcp_registry":
        return mcp_registry.fetch_mcp_registry(_int_cfg(cfg, "limit", 15))
    if source == "producthunt":
        return producthunt.fetch_producthunt(_int_cfg(cfg, "limit", 15))
    if source == "courses":
        return courses.fetch_courses(
            _int_cfg(cfg, "limit", 25),
            sitemap_limit=_int_cfg(cfg, "sitemap_limit", 35),
            google_limit=_int_cfg(cfg, "google_limit", 15),
            check_liveness=bool(cfg.get("check_liveness", False)),
            liveness_cap=_int_cfg(cfg, "liveness_cap", 60))
    if source == "models":
        return models_catalog.fetch_models(_int_cfg(cfg, "openrouter_limit", 12),
                                           _int_cfg(cfg, "ollama_limit", 12))
    if source == "jobs":
        return jobs.fetch_jobs(_int_cfg(cfg, "limit_per_source", 30))
    if source == "certs":
        return certs.fetch_certs()
    if source == "github_releases":
        repos = cfg.get("repos")
        return github_releases.fetch_releases(
            repos if isinstance(repos, list) and repos else None,
            _int_cfg(cfg, "per_repo", 2))
    raise ValueError(f"未知信息源：{source}，可选 {SOURCE_NAMES}")


def collect_all_detailed(config: dict | None = None, sources: list[str] | None = None,
                         sample: bool = False):
    """采集并返回每源运行统计（成功/条数/延迟/错误），供健康历史落库。"""
    import time
    config = config or {}
    wanted = sources or [s for s in SOURCE_NAMES
                         if ((config.get("sources") or {}).get(s, {}) or {}).get("enabled", True)]
    items: list[LearningItem] = []
    errors: dict[str, str] = {}
    stats: dict[str, dict] = {}
    for source in wanted:
        if source not in SOURCE_NAMES:
            errors[str(source)] = f"未知信息源，可选 {SOURCE_NAMES}"
            stats[str(source)] = {"ok": False, "count": 0, "latency_ms": 0,
                                  "error": errors[str(source)]}
            continue
        started = time.perf_counter()
        try:
            got = collect_source(source, config, sample=sample)
            latency = (time.perf_counter() - started) * 1000
            items += got
            stats[source] = {"ok": True, "count": len(got),
                             "latency_ms": round(latency, 1), "error": ""}
        except Exception as exc:  # 单源失败降级为样例（联网模式）或记录错误
            latency = (time.perf_counter() - started) * 1000
            errors[source] = str(exc)
            stats[source] = {"ok": False, "count": 0,
                             "latency_ms": round(latency, 1), "error": str(exc)}
            if not sample:
                try:
                    fallback = _sample(source)
                    items += fallback
                    stats[source]["count"] = len(fallback)
                    stats[source]["fallback"] = True
                except Exception:
                    pass
    return dedup_items(items), errors, stats


def collect_all(config: dict | None = None, sources: list[str] | None = None,
                sample: bool = False) -> tuple[list[LearningItem], dict[str, str]]:
    """采集全部（或指定）信息源并去重。返回 (条目, {信息源: 错误信息})。"""
    items, errors, _ = collect_all_detailed(config, sources=sources, sample=sample)
    return items, errors
