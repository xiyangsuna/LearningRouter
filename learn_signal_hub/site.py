"""公网静态站点生成器（GitHub Pages）。

把聚合条目生成 docs/data.json，并把公开版页面模板复制为 docs/index.html，
GitHub Pages 从 main 分支 /docs 目录发布后即可公网打开：
https://xiyangsuna.github.io/LearningRouter/

公网数据只放公开聚合条目和简报：个人收藏来源、笔记、反馈等私人数据
一律不进入 data.json（收藏/已读状态由访客浏览器 localStorage 保存）。

用法：
  python3 -m learn_signal_hub.cli build-site            # 联网采集后生成
  python3 -m learn_signal_hub.cli build-site --sample   # 离线样例生成
  python3 -m learn_signal_hub.cli build-site --from-db  # 用本地数据库生成（仍排除收藏）
"""
from __future__ import annotations

import copy
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .collectors import collect_all
from .collectors.rss_aggregator import dedup_items
from .models import LearningItem, is_safe_http_url
from .pipeline.daily_brief import load_sample_items, render_brief
from .pipeline.learning import learning_path, project_ideas
from .pipeline.scoring import rank_items
from .pipeline.summarize import classify_difficulty, rule_summary

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs"
TEMPLATE = Path(__file__).resolve().parent / "web" / "public.html"
PUBLIC_SOURCES = ["github", "rss", "arxiv", "hackernews", "v2ex", "reddit", "video"]
# 私人来源，永远不进公网数据
PRIVATE_SOURCES = {"favorites"}


def public_items(items: list[LearningItem]) -> list[LearningItem]:
    """过滤掉私人条目（个人收藏）；不安全链接（javascript: 等）清空后再上公网。"""
    out = []
    for item in items:
        if item.source in PRIVATE_SOURCES:
            continue
        if not is_safe_http_url(item.url):
            item = copy.copy(item)
            item.url = ""
        out.append(item)
    return out


def item_to_public(item: LearningItem, score: float) -> dict:
    """条目转公网卡片字段；不带 extra 里的笔记/反馈等私人状态。"""
    summary = rule_summary(item)
    return {
        "id": item.id,
        "title": item.title,
        "url": item.url,
        "source": item.source,
        "source_type": item.source_type,
        "author": item.author,
        "tags": item.tags,
        "difficulty": classify_difficulty(item),
        "score": score,
        "heat": item.heat,
        "published_at": item.published_at,
        "summary": item.summary,
        "one_liner": summary["one_liner"],
        "key_points": summary["key_points"],
        "why": summary["why"],
        "prerequisites": summary["prerequisites"],
    }


def build_site_data(items: list[LearningItem],
                    interests: list[str] | dict[str, float] | None = None,
                    data_source: str = "离线样例",
                    generated_at: str | None = None,
                    top_n: int = 10) -> dict:
    """把条目组装成公网站点数据（条目、简报、路径、统计）。"""
    items = dedup_items(public_items(items))
    top_n = max(0, int(top_n))
    ranked = rank_items(items, interests)
    cards = [item_to_public(item, score) for item, score in ranked]
    return {
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        "data_source": data_source,
        "stats": {
            "total": len(cards),
            "sources": dict(Counter(c["source"] for c in cards)),
            "tags": dict(Counter(t for c in cards for t in c["tags"])),
        },
        "items": cards,
        "brief_top": cards[:top_n],
        "brief_markdown": render_brief(items, interests, top_n=top_n),
        "project_ideas": project_ideas(items),
        # 公网页面只展示前 20 步，避免路径过长；完整路径本地 CLI 生成
        "path": learning_path(items, interests=list(interests) if interests else None)[:20],
    }


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def write_site(data: dict, out_dir: Path | str = DEFAULT_OUT) -> dict:
    """写 docs/data.json + docs/index.html + docs/.nojekyll，返回文件路径。

    先读模板再写文件、每个文件原子替换，避免中途失败留下半截 data.json
    被 Actions 提交到公网。
    """
    template = TEMPLATE.read_text(encoding="utf-8")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    data_path = out / "data.json"
    _atomic_write(data_path, json.dumps(data, ensure_ascii=False, indent=2))
    index_path = out / "index.html"
    _atomic_write(index_path, template)
    nojekyll = out / ".nojekyll"
    _atomic_write(nojekyll, "")
    return {"data": str(data_path), "index": str(index_path), "nojekyll": str(nojekyll)}


def collect_for_site(config: dict | None = None, sample: bool = False,
                     store=None) -> tuple[list[LearningItem], str]:
    """采集公网数据：真实采集优先，单源失败自动降级样例；无数据时离线兜底。

    返回 (条目, 数据来源说明)。store 传入且有数据时优先用数据库（排除收藏）。
    """
    if store is not None:
        items = public_items(store.all_learning_items())
        if items:
            return items, "本地数据库（公开条目）"
    if sample:
        return public_items(load_sample_items()), "离线样例"
    items, errors = collect_all(config, sources=PUBLIC_SOURCES, sample=False)
    items = public_items(items)
    if not items:
        return public_items(load_sample_items()), "离线样例（联网采集无数据，自动兜底）"
    if errors:
        failed = "、".join(sorted(errors))
        return items, f"真实采集（{failed} 失败，已降级样例）"
    return items, "真实采集"


def build_site(config: dict | None = None, sample: bool = False, store=None,
               interests: list[str] | dict[str, float] | None = None,
               out_dir: Path | str = DEFAULT_OUT) -> dict:
    """一键生成公网站点，返回 {条目数, 数据来源, 文件路径}。"""
    items, data_source = collect_for_site(config, sample=sample, store=store)
    data = build_site_data(items, interests=interests, data_source=data_source)
    files = write_site(data, out_dir)
    return {"total": data["stats"]["total"], "data_source": data_source,
            "generated_at": data["generated_at"], "files": files, "data": data}
