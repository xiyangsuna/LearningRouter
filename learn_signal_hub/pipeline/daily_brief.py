"""每日学习简报生成器。

把聚合后的条目变成 Markdown 简报：今日信号、主题分组、
学习卡片（含练习题）、今日 3 个小项目建议、学习路径入口。
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from ..collectors import collect_all
from ..collectors.rss_aggregator import dedup_items, tag_item
from ..models import LearningItem
from .learning import make_card, project_ideas
from .scoring import rank_items

ROOT = Path(__file__).resolve().parents[2]


def load_sample_items() -> list[LearningItem]:
    """全部信息源的离线样例 + 补充样例条目，去重后返回。"""
    items, _ = collect_all(sample=True)
    sample_json = ROOT / "sample_data" / "sample_items.json"
    if sample_json.exists():
        for row in json.loads(sample_json.read_text(encoding="utf-8")):
            items.append(tag_item(LearningItem.from_dict(row)))
    return dedup_items(items)


def render_brief(items: list[LearningItem],
                 interests: list[str] | dict[str, float] | None = None,
                 today: str | None = None, top_n: int = 10,
                 personal_weights: dict[str, float] | None = None) -> str:
    today = today or date.today().isoformat()
    ranked = rank_items(items, interests, personal_weights=personal_weights)[:top_n]
    lines = [f"# 每日学习简报 · {today}", "",
             f"共聚合 {len(items)} 条学习信号，按热度、新鲜度、你的兴趣和个人反馈排序，精选 {len(ranked)} 条。", "",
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
        card = make_card(item)
        lines += [f"### {card['title']}", "",
                  f"- 一句话：{card['one_liner']}",
                  f"- 为什么值得学：{card['why']}",
                  f"- 难度：{card['difficulty']} · 前置：{'；'.join(card['prerequisites'])}",
                  "- 要点：" + "；".join(card["key_points"]),
                  f"- 小练习：{card['exercises'][0]}", ""]
    lines += ["## 今日 3 个小项目建议", ""]
    for n, idea in enumerate(project_ideas([i for i, _ in ranked]), 1):
        lines.append(f"{n}. {idea['kind']}：{idea['idea']}")
    lines += ["", "## 学习路径", "",
              "运行 `python3 -m learn_signal_hub.cli path --topic AI --sample` "
              "生成按难度排序的学习路径。", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成每日学习简报（Markdown）")
    parser.add_argument("--sample", action="store_true", help="用离线样例数据，不联网")
    parser.add_argument("--output", help="把简报写到文件，而不是打印")
    parser.add_argument("--interests", default="", help="逗号分隔的兴趣标签，如 AI,Agent,Python")
    args = parser.parse_args(argv)
    items = load_sample_items()
    interests = [s.strip() for s in args.interests.split(",") if s.strip()] or None
    brief = render_brief(items, interests)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(brief, encoding="utf-8")
        print(f"已写入 {args.output}")
    else:
        print(brief)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
