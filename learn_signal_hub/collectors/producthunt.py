"""Product Hunt 采集器：公开 Atom Feed（新工具信号）。

GraphQL API 需 OAuth Token，不用；官方 Feed 已实测可解析。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..http_client import fetch_text
from ..models import LearningItem
from .rss_aggregator import parse_feed

FEED = "https://www.producthunt.com/feed"

SAMPLE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Product Hunt</title>
  <entry>
    <title>ScreenFit</title>
    <link rel="alternate" type="text/html" href="https://www.producthunt.com/products/screenfit"/>
    <summary>AI tool that fits screenshots into any device frame for product launches.</summary>
    <published>2026-12-12T00:00:00Z</published>
  </entry>
  <entry>
    <title>SoloRiff</title>
    <link rel="alternate" type="text/html" href="https://www.producthunt.com/products/soloriff"/>
    <summary>Turn a solo recording into a full band arrangement with AI.</summary>
    <published>2026-12-12T00:00:00Z</published>
  </entry>
</feed>"""


def parse_producthunt_feed(xml_text: str, limit: int = 15) -> list[LearningItem]:
    items = parse_feed(xml_text, source="producthunt", platform="Product Hunt",
                       source_type="tool", item_type="tool")
    out = []
    for item in items:
        if not item.url:
            continue  # 无链接的条目无法打开，跳过
        if "Tool" not in item.tags:
            item.tags = sorted(set(item.tags) | {"Tool"})
        item.extra.setdefault("via", "producthunt-feed")
        out.append(item)
    return out[:max(1, int(limit))]


def fetch_producthunt(limit: int = 15, timeout: int = 15) -> list[LearningItem]:
    text = fetch_text(FEED, timeout=timeout,
                      headers={"User-Agent": "LearningRouter/1.0 (+rss reader)"})
    return parse_producthunt_feed(text, limit)


def sample_items() -> list[LearningItem]:
    return parse_producthunt_feed(SAMPLE_ATOM)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Product Hunt Feed 采集")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_producthunt()
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    text = json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已写入 {args.output}，共 {len(items)} 条")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
