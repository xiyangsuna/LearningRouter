"""GitHub Releases 采集器：关键仓库版本发布（Atom，不吃 API 限流）。

固定盯 12 个与 Agent/RAG/Java/FDE 方向直接相关的仓库：
https://github.com/{owner}/{repo}/releases.atom
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..http_client import fetch_text
from ..models import LearningItem
from .rss_aggregator import parse_feed

DEFAULT_REPOS = [
    "langchain-ai/langchain", "langchain-ai/langgraph", "spring-projects/spring-ai",
    "ollama/ollama", "vllm-project/vllm", "run-llama/llama_index",
    "langgenius/dify", "crewAIInc/crewAI", "microsoft/autogen",
    "microsoft/semantic-kernel", "modelcontextprotocol/python-sdk",
    "huggingface/transformers",
]

SAMPLE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Release notes from langgraph</title>
  <entry>
    <title>1.3.3</title>
    <link rel="alternate" type="text/html" href="https://github.com/langchain-ai/langgraph/releases/tag/1.3.3"/>
    <content>LangGraph 1.3.3 release notes.</content>
    <published>2026-12-11T00:00:00Z</published>
  </entry>
</feed>"""


def parse_releases_atom(xml_text: str, repo: str, limit: int = 2) -> list[LearningItem]:
    items = parse_feed(xml_text, source="github_releases", platform="GitHub",
                       source_type="release", item_type="project")
    out = []
    for item in items[:max(1, int(limit))]:
        version = item.title.strip()
        item.title = f"{repo} 发布 {version}"
        item.extra.update({"repo": repo, "release_url": item.url, "version": version})
        if "Release" not in item.tags:
            item.tags = sorted(set(item.tags) | {"Release"})
        out.append(item)
    return out


def fetch_releases(repos: list[str] | None = None, per_repo: int = 2,
                   timeout: int = 15) -> list[LearningItem]:
    repos = repos or DEFAULT_REPOS
    items: list[LearningItem] = []
    errors = []

    def _one(repo):
        text = fetch_text(f"https://github.com/{repo}/releases.atom", timeout=timeout,
                          headers={"User-Agent": "LearningRouter/1.0 (+rss reader)"})
        return parse_releases_atom(text, repo, per_repo)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_one, repo): repo for repo in repos}
        for future, repo in futures.items():
            try:
                items += future.result()
            except Exception as exc:
                errors.append(f"{repo}: {exc}")
    if not items and errors:
        raise RuntimeError("；".join(errors))
    return items


def sample_items() -> list[LearningItem]:
    return parse_releases_atom(SAMPLE_ATOM, "langchain-ai/langgraph")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="GitHub Releases 采集（Atom）")
    p.add_argument("--repo", action="append", help="owner/repo，可重复")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_releases(args.repo)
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
