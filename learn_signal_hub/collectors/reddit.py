"""Reddit 采集器：公开 JSON / RSS 接口（遵守 Reddit 条款，低频、带 UA）。

注意：Reddit 可能对未认证请求返回 403；失败时自动回退离线样例。
正式长期使用建议申请 Reddit API 应用并使用 OAuth。
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from ..http_client import fetch_bytes, fetch_text
from ..models import LearningItem, safe_float
from .rss_aggregator import parse_feed, tag_item

ROOT = Path(__file__).resolve().parents[2]
UA = "LearningRouter/1.0 (personal learning aggregator)"


def parse_reddit_listing(data: dict) -> list[LearningItem]:
    items = []
    for child in ((data.get("data") or {}).get("children") or []):
        post = child.get("data") or {}
        created = post.get("created_utc")
        published = (datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                     if isinstance(created, (int, float)) else "")
        permalink = post.get("permalink", "")
        item = LearningItem(
            title=post.get("title", ""),
            url=post.get("url") or (f"https://www.reddit.com{permalink}" if permalink else ""),
            source="reddit", source_type="discussion",
            summary=(post.get("selftext") or "")[:400], author=post.get("author", ""),
            published_at=published, heat=safe_float(post.get("score")),
            extra={"subreddit": post.get("subreddit", ""),
                   "comments": post.get("num_comments", 0),
                   "reddit_url": f"https://www.reddit.com{permalink}" if permalink else ""})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def _validate_subreddit(sub: str) -> str:
    # 版块名拼进 URL 路径前先校验，防止 ../ 或 ?# 之类改写请求地址
    if not re.fullmatch(r"[A-Za-z0-9_]{1,21}", str(sub or "")):
        raise ValueError(f"非法 subreddit 名：{sub!r}")
    return str(sub)


def fetch_reddit(subreddits: list[str] | None = None, limit: int = 15,
                 timeout: int = 15) -> list[LearningItem]:
    """逐个版块采集；单个版块失败不丢掉其他版块，全部失败才抛错走降级。"""
    if isinstance(subreddits, str):
        subreddits = [subreddits]
    limit = max(1, min(100, int(limit)))
    items: list[LearningItem] = []
    errors: list[str] = []
    for sub in subreddits or ["MachineLearning"]:
        try:
            sub = _validate_subreddit(sub)
            url = (f"https://www.reddit.com/r/{urllib.parse.quote(sub)}/hot.json"
                   f"?limit={limit}&raw_json=1")
            body = fetch_bytes(url, timeout=timeout, headers={"User-Agent": UA})
            items += parse_reddit_listing(json.loads(body.decode("utf-8")))
        except Exception as exc:
            errors.append(f"{sub}: {exc}")
    if not items and errors:
        raise RuntimeError("；".join(errors))
    return items


def fetch_reddit_rss(subreddit: str, timeout: int = 15) -> list[LearningItem]:
    """RSS 备选通道：r/<sub>/.rss。"""
    subreddit = _validate_subreddit(subreddit)
    url = f"https://www.reddit.com/r/{urllib.parse.quote(subreddit)}/.rss"
    items = parse_feed(fetch_text(url, timeout=timeout, headers={"User-Agent": UA}),
                       source="reddit")
    for item in items:
        item.source_type = "discussion"
    return items


def sample_items() -> list[LearningItem]:
    sample = ROOT / "sample_data" / "sample_reddit.json"
    return parse_reddit_listing(json.loads(sample.read_text(encoding="utf-8"))) if sample.exists() else []


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Reddit 采集（公开 JSON/RSS，离线样例兜底）")
    p.add_argument("--subreddit", action="append", dest="subreddits")
    p.add_argument("--sample", action="store_true")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_reddit(args.subreddits)
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
