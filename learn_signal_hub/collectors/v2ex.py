"""V2EX 采集器：官方公开 API /api/topics/hot.json，离线样例兜底。"""
from __future__ import annotations

import argparse
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from ..models import LearningItem
from .rss_aggregator import tag_item

API = "https://www.v2ex.com/api/topics/hot.json"
ROOT = Path(__file__).resolve().parents[2]


def parse_v2ex_topics(data: list) -> list[LearningItem]:
    items = []
    for topic in data or []:
        created = topic.get("created") or topic.get("last_modified")
        published = (datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                     if isinstance(created, (int, float)) else "")
        node = topic.get("node") or {}
        member = topic.get("member") or {}
        item = LearningItem(
            title=topic.get("title", ""), url=topic.get("url", ""),
            source="v2ex", source_type="discussion",
            summary=(topic.get("content") or "")[:400],
            author=member.get("username", "") if isinstance(member, dict) else "",
            published_at=published, heat=float(topic.get("replies") or 0),
            extra={"node": node.get("title", "") if isinstance(node, dict) else ""})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def fetch_v2ex(timeout: int = 15) -> list[LearningItem]:
    req = urllib.request.Request(API, headers={"User-Agent": "LearningRouter/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return parse_v2ex_topics(json.loads(resp.read().decode("utf-8")))


def sample_items() -> list[LearningItem]:
    sample = ROOT / "sample_data" / "sample_v2ex.json"
    return parse_v2ex_topics(json.loads(sample.read_text(encoding="utf-8"))) if sample.exists() else []


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="V2EX 热门主题采集（官方 API，离线样例兜底）")
    p.add_argument("--sample", action="store_true")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_v2ex()
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
