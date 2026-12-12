"""arXiv 论文采集器：官方 export.arxiv.org API（Atom），低频使用，离线样例兜底。"""
from __future__ import annotations

import argparse
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from ..http_client import fetch_text
from ..models import LearningItem
from .rss_aggregator import tag_item

API = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
ROOT = Path(__file__).resolve().parents[2]


def parse_arxiv_atom(xml_text: str) -> list[LearningItem]:
    if "<!ENTITY" in xml_text.upper():
        raise ValueError("拒绝解析带 ENTITY 声明的 XML")
    root = ET.fromstring(xml_text)
    items = []
    for entry in root.findall("a:entry", NS):
        def text(name: str) -> str:
            el = entry.find(f"a:{name}", NS)
            return re.sub(r"\s+", " ", el.text or "").strip() if el is not None else ""
        authors = [re.sub(r"\s+", " ", (a.findtext("a:name", "", NS) or "")).strip()
                   for a in entry.findall("a:author", NS)]
        categories = [c.get("term", "") for c in entry.findall("a:category", NS)]
        link = text("id")
        item = LearningItem(
            title=text("title"), url=link, source="arxiv", source_type="paper",
            summary=text("summary")[:600], author=", ".join(authors[:3]),
            tags=["Paper"], published_at=text("published"),
            extra={"categories": categories, "authors": authors})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def fetch_arxiv(query: str = "cat:cs.AI", max_results: int = 10, timeout: int = 20) -> list[LearningItem]:
    max_results = max(1, min(100, int(max_results)))
    q = urllib.parse.urlencode({"search_query": query, "start": 0, "max_results": max_results,
                                "sortBy": "submittedDate", "sortOrder": "descending"})
    text = fetch_text(f"{API}?{q}", timeout=timeout,
                      headers={"User-Agent": "LearningRouter/1.0 (personal learning aggregator)"})
    return parse_arxiv_atom(text)


def sample_items() -> list[LearningItem]:
    sample = ROOT / "sample_data" / "sample_arxiv.xml"
    if sample.exists():
        return parse_arxiv_atom(sample.read_text(encoding="utf-8"))
    return [tag_item(LearningItem(title="Attention Is All You Need", url="https://arxiv.org/abs/1706.03762",
                                  source="arxiv", source_type="paper", tags=["Paper"],
                                  summary="Transformer 架构原始论文。"))]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="arXiv 论文采集（官方 API，离线样例兜底）")
    p.add_argument("--query", default="cat:cs.AI OR cat:cs.CL")
    p.add_argument("--max-results", type=int, default=10)
    p.add_argument("--sample", action="store_true")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_arxiv(args.query, args.max_results)
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
