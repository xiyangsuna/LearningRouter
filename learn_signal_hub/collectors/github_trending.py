"""模块 1：GitHub 热门项目采集器。

用 GitHub 官方 Search API（无需 token 即可低频使用，遵守速率限制），
按最近活跃 + star 排序，近似 Trending。联网失败或 --sample 时用离线样例。
"""
from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path

from ..models import LearningItem
from .rss_aggregator import tag_item

API = "https://api.github.com/search/repositories"

SAMPLE_REPOS = [
    {"full_name": "example/agent-memory", "html_url": "https://github.com/example/agent-memory",
     "description": "Agent memory and context compression for LLM apps", "stargazers_count": 2236,
     "language": "Python", "updated_at": "2026-12-11T10:00:00Z", "owner": {"login": "example"}},
    {"full_name": "example/rss-reader-ai", "html_url": "https://github.com/example/rss-reader-ai",
     "description": "AI RSS reader with summarization and tagging", "stargazers_count": 860,
     "language": "TypeScript", "updated_at": "2026-12-10T10:00:00Z", "owner": {"login": "example"}},
    {"full_name": "example/video-subtitle-tool", "html_url": "https://github.com/example/video-subtitle-tool",
     "description": "短视频字幕提取与摘要工具，支持 Bilibili / YouTube 元数据", "stargazers_count": 512,
     "language": "Python", "updated_at": "2026-12-09T10:00:00Z", "owner": {"login": "example"}},
]


def repo_to_item(repo: dict) -> LearningItem:
    item = LearningItem(
        title=repo.get("full_name", ""),
        url=repo.get("html_url", ""),
        source="github",
        source_type="project",
        summary=repo.get("description") or "",
        author=(repo.get("owner") or {}).get("login", ""),
        published_at=repo.get("updated_at", ""),
        heat=float(repo.get("stargazers_count", 0)),
        extra={"language": repo.get("language"), "forks": repo.get("forks_count", 0)},
    )
    return tag_item(item)


def parse_search_response(data: dict) -> list[LearningItem]:
    return [repo_to_item(r) for r in data.get("items", [])]


def fetch_trending(query: str = "ai agent", per_page: int = 20, timeout: int = 15) -> list[LearningItem]:
    q = urllib.parse.urlencode({"q": query, "sort": "stars", "order": "desc", "per_page": per_page})
    req = urllib.request.Request(f"{API}?{q}", headers={
        "User-Agent": "LearningRouter/0.1", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - GitHub 官方 API
        return parse_search_response(json.loads(resp.read().decode("utf-8")))


def sample_items() -> list[LearningItem]:
    return [repo_to_item(r) for r in SAMPLE_REPOS]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GitHub 热门项目采集（Search API，离线样例兜底）")
    parser.add_argument("--query", default="ai agent", help="搜索关键词")
    parser.add_argument("--sample", action="store_true", help="只用离线样例，不联网")
    parser.add_argument("--output", help="把 JSON 写到文件，而不是打印")
    args = parser.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_trending(args.query)
        except Exception as exc:  # 联网失败时兜底，保证离线可跑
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
