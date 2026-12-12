"""模块 2：RSS / 博客聚合器。

- 只用标准库解析 RSS 2.0 和 Atom
- 去重：规范化 URL 哈希 + 标题相似度
- 打标：关键词规则（中英文），后续可换成 LLM 分类
采集原则：优先 API / RSS，遵守来源的 robots 与服务条款，不做违规抓取。
"""
from __future__ import annotations

import argparse
import difflib
import json
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

from ..models import LearningItem, normalize_url

TAG_KEYWORDS: dict[str, list[str]] = {
    "AI": ["ai", "llm", "大模型", "人工智能", "gpt", "transformer"],
    "Agent": ["agent", "智能体", "mcp", "tool use", "工具调用"],
    "RAG": ["rag", "检索增强", "向量", "embedding", "知识库"],
    "Python": ["python", "fastapi", "django", "flask"],
    "Frontend": ["react", "vue", "next.js", "前端", "typescript", "javascript"],
    "Backend": ["后端", "api", "数据库", "postgres", "redis", "docker"],
    "Video": ["视频", "短视频", "抖音", "bilibili", "youtube", "字幕"],
    "Paper": ["论文", "arxiv", "paper", "研究"],
    "Project": ["开源", "github", "项目", "仓库", "star"],
    "Data": ["数据分析", "sql", "sqlite", "pandas", "数据分析", "etl"],
    "DevOps": ["devops", "kubernetes", "k8s", "ci/cd", "部署", "运维", "linux"],
    "Security": ["安全", "security", "漏洞", "加密", "认证", "oauth"],
    "Mobile": ["移动", "android", "ios", "flutter", "小程序", "app 开发"],
    "Math": ["数学", "算法", "algorithm", "概率", "线性代数", "统计"],
    "English": ["英语", "english", "口语", "听力", "单词"],
    "Career": ["面试", "求职", "简历", "职业", "职场", "career"],
    "Course": ["课程", "教程", "tutorial", "course", "入门", "学习路线"],
    "Discussion": ["讨论", "热议", "ask hn", "show hn", "社区"],
}


def tag_text(text: str) -> list[str]:
    low = text.lower()
    return [tag for tag, words in TAG_KEYWORDS.items() if any(w in low for w in words)]


def tag_item(item: LearningItem) -> LearningItem:
    found = tag_text(f"{item.title} {item.summary}")
    item.tags = sorted(set(item.tags) | set(found))
    return item


def title_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.strip().lower(), b.strip().lower()).ratio()


def dedup_items(items: list[LearningItem], title_threshold: float = 0.88) -> list[LearningItem]:
    """去重：URL 相同直接去掉；标题高度相似也去掉，保留热度更高的一条。"""
    kept: list[LearningItem] = []
    seen_urls: set[str] = set()
    for item in sorted(items, key=lambda x: x.heat, reverse=True):
        url = normalize_url(item.url)
        if url and url in seen_urls:
            continue
        if any(title_similarity(item.title, k.title) >= title_threshold for k in kept):
            continue
        kept.append(item)
        if url:
            seen_urls.add(url)
    return kept


def _text(el, *names: str) -> str:
    for name in names:
        child = el.find(name)
        if child is not None and child.text:
            return child.text.strip()
    return ""


def _parse_date(text: str) -> str:
    if not text:
        return ""
    try:
        return parsedate_to_datetime(text).isoformat()
    except Exception:
        return text  # 已是 ISO 格式时原样保留


def parse_feed(xml_text: str, source: str = "rss") -> list[LearningItem]:
    root = ET.fromstring(xml_text)
    items: list[LearningItem] = []
    # RSS 2.0: channel/item
    for node in root.iter("item"):
        items.append(LearningItem(
            title=_text(node, "title"),
            url=_text(node, "link"),
            source=source,
            source_type="article",
            summary=_text(node, "description"),
            published_at=_parse_date(_text(node, "pubDate")),
        ))
    # Atom: entry（带命名空间时用通配）
    if not items:
        for node in root.iter():
            if node.tag.endswith("}entry") or node.tag == "entry":
                title = summary = published = link = ""
                for child in node:
                    tag = child.tag.rsplit("}", 1)[-1]
                    if tag == "title":
                        title = (child.text or "").strip()
                    elif tag in ("summary", "content"):
                        summary = (child.text or "").strip()
                    elif tag in ("published", "updated"):
                        published = (child.text or "").strip()
                    elif tag == "link" and child.get("href"):
                        link = child.get("href", "")
                items.append(LearningItem(title=title, url=link, source=source,
                                           source_type="article", summary=summary,
                                           published_at=published))
    return [tag_item(i) for i in items if i.title]


def fetch_feed(url: str, timeout: int = 15) -> list[LearningItem]:
    req = urllib.request.Request(url, headers={"User-Agent": "LearningRouter/1.0 (+rss reader)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 用户提供的 RSS 地址
        return parse_feed(resp.read().decode("utf-8", errors="ignore"), source=url)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSS 聚合：解析、去重、打标")
    parser.add_argument("--file", help="本地 RSS/Atom XML 文件")
    parser.add_argument("--url", help="RSS 地址（联网）")
    args = parser.parse_args(argv)
    if args.url:
        items = fetch_feed(args.url)
    elif args.file:
        items = parse_feed(Path(args.file).read_text(encoding="utf-8"), source=args.file)
    else:
        sample = Path(__file__).resolve().parents[2] / "sample_data" / "sample_rss.xml"
        items = parse_feed(sample.read_text(encoding="utf-8"), source="sample_rss")
    items = dedup_items(items)
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
