"""模块 3b：每日学习简报生成器。

把聚合后的条目变成 Markdown 简报：今日信号、学习卡片、今日 3 个小项目建议。
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from ..collectors.github_trending import sample_items as github_sample
from ..collectors.rss_aggregator import dedup_items, parse_feed, tag_item
from ..models import LearningItem
from .scoring import rank_items

ROOT = Path(__file__).resolve().parents[2]


def load_sample_items() -> list[LearningItem]:
    items: list[LearningItem] = []
    items += github_sample()
    sample_json = ROOT / "sample_data" / "sample_items.json"
    if sample_json.exists():
        for row in json.loads(sample_json.read_text(encoding="utf-8")):
            items.append(tag_item(LearningItem.from_dict(row)))
    sample_rss = ROOT / "sample_data" / "sample_rss.xml"
    if sample_rss.exists():
        items += parse_feed(sample_rss.read_text(encoding="utf-8"), source="sample_rss")
    return dedup_items(items)


def render_brief(items: list[LearningItem], interests: list[str] | None = None,
                 today: str | None = None, top_n: int = 10) -> str:
    today = today or date.today().isoformat()
    ranked = rank_items(items, interests)[:top_n]
    lines = [f"# 每日学习简报 · {today}", "",
             f"共聚合 {len(items)} 条学习信号，按热度、新鲜度和你的兴趣排序，精选 {len(ranked)} 条。", "",
             "## 今日学习信号", ""]
    for rank, (item, score) in enumerate(ranked, 1):
        tags = "、".join(item.tags) if item.tags else "未分类"
        lines.append(f"{rank}. **[{item.title}]({item.url})**（{item.source} · {tags} · 分数 {score}）")
        if item.summary:
            lines.append(f"   - {item.summary}")
    lines += ["", "## 按主题分组", ""]
    groups: dict[str, list[str]] = defaultdict(list)
    for item, _ in ranked:
        for tag in item.tags or ["未分类"]:
            groups[tag].append(item.title)
    for tag in sorted(groups):
        lines.append(f"- **{tag}**：{'；'.join(groups[tag])}")
    lines += ["", "## 学习卡片（精选前 3 条）", ""]
    for item, _ in ranked[:3]:
        lines += [f"### {item.title}", "",
                  f"- 一句话：{item.summary or '打开链接看原文摘要。'}",
                  f"- 为什么值得学：来自 {item.source}，标签 {'、'.join(item.tags) or '未分类'}，热度 {item.heat:g}。",
                  "- 小练习：用自己的话写 3 句总结，再想一个能在一小时内做完的小实验。", ""]
    lines += ["## 今日 3 个小项目建议", "",
              "1. 工具型：把今天最高分的一条信号做成一个小 CLI 或脚本。",
              "2. 应用型：给平台加一个小功能，比如收藏、已读或标签筛选。",
              "3. 学习型：复刻一个热门项目的小版本，写清楚原理和中文文档。", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成每日学习简报（Markdown）")
    parser.add_argument("--sample", action="store_true", help="用离线样例数据，不联网")
    parser.add_argument("--output", help="把简报写到文件，而不是打印")
    parser.add_argument("--interests", default="", help="逗号分隔的兴趣标签，如 AI,Agent,Python")
    args = parser.parse_args(argv)
    # MVP 阶段默认就是样例数据；联网采集在 collectors 里单独运行后喂进来
    items = load_sample_items()
    interests = [s.strip() for s in args.interests.split(",") if s.strip()] or None
    brief = render_brief(items, interests)
    if args.output:
        Path(args.output).write_text(brief, encoding="utf-8")
        print(f"已写入 {args.output}")
    else:
        print(brief)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
