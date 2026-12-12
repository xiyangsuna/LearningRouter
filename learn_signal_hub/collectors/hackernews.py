"""Hacker News 采集器：Algolia HN Search API（官方推荐的检索接口），离线样例兜底。"""
from __future__ import annotations

import argparse
import json
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem, safe_float
from .rss_aggregator import tag_item

API = "https://hn.algolia.com/api/v1/search"
ROOT = Path(__file__).resolve().parents[2]


def parse_hn_response(data: dict) -> list[LearningItem]:
    items = []
    for hit in data.get("hits", []):
        object_id = str(hit.get("objectID", ""))
        url = hit.get("url") or f"https://news.ycombinator.com/item?id={object_id}"
        published = hit.get("created_at", "")
        if not published and hit.get("created_at_i"):
            published = datetime.fromtimestamp(hit["created_at_i"], tz=timezone.utc).isoformat()
        item = LearningItem(
            title=hit.get("title") or hit.get("story_title") or "", url=url,
            source="hackernews", source_type="discussion",
            summary=(hit.get("story_text") or "")[:400], author=hit.get("author", ""),
            published_at=published, heat=safe_float(hit.get("points")),
            extra={"comments": hit.get("num_comments", 0),
                   "hn_url": f"https://news.ycombinator.com/item?id={object_id}"})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def fetch_hackernews(query: str = "AI agent", hits_per_page: int = 20, timeout: int = 15) -> list[LearningItem]:
    hits_per_page = max(1, min(100, int(hits_per_page)))
    q = urllib.parse.urlencode({"query": query, "tags": "story", "hitsPerPage": hits_per_page})
    body = fetch_bytes(f"{API}?{q}", timeout=timeout, headers={"User-Agent": "LearningRouter/1.0"})
    return parse_hn_response(json.loads(body.decode("utf-8")))


def sample_items() -> list[LearningItem]:
    sample = ROOT / "sample_data" / "sample_hn.json"
    if sample.exists():
        return parse_hn_response(json.loads(sample.read_text(encoding="utf-8")))
    return []


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Hacker News 采集（Algolia HN API，离线样例兜底）")
    p.add_argument("--query", default="AI agent")
    p.add_argument("--sample", action="store_true")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_hackernews(args.query)
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
