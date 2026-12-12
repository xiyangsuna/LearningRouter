"""模块 3a：学习信号评分排序。

分数 = 热度（对数） + 新鲜度衰减 + 与用户兴趣的相关性 + 可运行性加分。
权重写在函数参数里，方便后面按个人反馈调整（个人化）。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from ..models import LearningItem

DEFAULT_INTERESTS = ["AI", "Agent", "RAG", "Python", "Video", "Project"]


def freshness_score(item: LearningItem, now: datetime | None = None) -> float:
    dt = item.published_dt()
    if dt is None:
        return 0.3
    now = now or datetime.now(timezone.utc)
    days = max(0.0, (now - dt).total_seconds() / 86400)
    return math.exp(-days / 14)  # 两周左右衰减到约 37%


def relevance_score(item: LearningItem, interests: list[str] | None = None) -> float:
    interests = interests or DEFAULT_INTERESTS
    if not interests:
        return 0.0
    hits = len(set(item.tags) & set(interests))
    return min(1.0, hits / max(1, min(3, len(interests))))


def score_item(item: LearningItem, interests: list[str] | None = None,
               now: datetime | None = None) -> float:
    heat = math.log10(item.heat + 1) / 4          # 10000 热度约等于 1
    fresh = freshness_score(item, now)
    relevant = relevance_score(item, interests)
    runnable = 0.15 if item.source_type == "project" and item.extra.get("language") else 0.0
    return round(0.35 * heat + 0.30 * fresh + 0.35 * relevant + runnable, 4)


def rank_items(items: list[LearningItem], interests: list[str] | None = None,
               now: datetime | None = None) -> list[tuple[LearningItem, float]]:
    scored = [(item, score_item(item, interests, now)) for item in items]
    return sorted(scored, key=lambda pair: pair[1], reverse=True)
