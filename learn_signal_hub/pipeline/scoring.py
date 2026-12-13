"""学习信号评分排序（含个人化）。

分数 = 热度（对数） + 新鲜度衰减 + 兴趣相关性（支持权重） + 可运行性
     + 个人化：收藏/喜欢加分、不喜欢减分、与你收藏标签相似加分、已读降权。
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timezone

from ..models import LearningItem, safe_float

DEFAULT_INTERESTS = ["AI", "Agent", "RAG", "Python", "Video", "Project"]


# 长效条目（课程/证书）衰减更慢：目录信息以月计仍然有效
_HALF_LIFE_DAYS = {"course": 90.0, "cert": 180.0, "job": 21.0, "paper": 21.0}


def freshness_score(item: LearningItem, now: datetime | None = None) -> float:
    dt = item.published_dt()
    if dt is None:
        return 0.5 if item.item_type in ("course", "cert") else 0.3
    now = now or datetime.now(timezone.utc)
    days = max(0.0, (now - dt).total_seconds() / 86400)
    return math.exp(-days / _HALF_LIFE_DAYS.get(item.item_type, 14.0))


def type_bonus(item: LearningItem, interests=None) -> float:
    """类型修正：可立即动手学的加分，退役证书降权避坑，岗位按技能交集加分。"""
    bonus = 0.0
    if item.item_type == "tool":
        bonus += 0.05
    elif item.item_type == "course":
        bonus += 0.05
    elif item.item_type == "cert":
        bonus += -0.08 if item.extra.get("status") == "retired" else 0.03
    elif item.item_type == "job":
        wanted = set(interests) if isinstance(interests, (list, tuple, set)) else set(interests or [])
        hits = len(set(item.job_skills) & wanted) if wanted else len(item.job_skills)
        bonus += min(0.10, 0.03 * hits)
    return bonus


def relevance_score(item: LearningItem, interests: list[str] | dict[str, float] | None = None) -> float:
    if interests is None:
        interests = DEFAULT_INTERESTS
    if isinstance(interests, dict):
        if not interests:
            return 0.0
        total = sum(max(0.0, safe_float(interests.get(tag, 0.0))) for tag in set(item.tags))
        return min(1.0, total / 2.0)  # 命中两个高权重标签约等于满分
    if not interests:
        return 0.0
    hits = len(set(item.tags) & set(interests))
    return min(1.0, hits / max(1, min(3, len(interests))))


def personal_score(item: LearningItem,
                   personal_weights: dict[str, float] | None = None) -> float:
    """个人化分：条目自身状态 + 与收藏/反馈标签的相似度。"""
    score = 0.0
    if item.extra.get("favorite") or item.source == "favorites":
        score += 0.20
    feedback = max(-1.0, min(1.0, safe_float(item.extra.get("feedback"))))
    score += 0.25 * feedback          # 喜欢 +0.25，不喜欢 -0.25
    if item.extra.get("read"):
        score -= 0.10                  # 已读的往后排，把位置让给新内容
    if personal_weights:
        affinity = sum(safe_float(personal_weights.get(tag, 0.0)) for tag in set(item.tags))
        score += max(-0.20, min(0.20, affinity * 0.05))
    return score


def score_item(item: LearningItem, interests: list[str] | dict[str, float] | None = None,
               now: datetime | None = None,
               personal_weights: dict[str, float] | None = None) -> float:
    # 热度可为负（Reddit 差评）或异常值，先钳制再取对数，避免 math domain error
    heat = min(1.0, math.log10(max(0.0, safe_float(item.heat)) + 1) / 4)
    fresh = freshness_score(item, now)
    relevant = relevance_score(item, interests)
    runnable = 0.15 if item.source_type == "project" and item.extra.get("language") else 0.0
    personal = personal_score(item, personal_weights)
    score = (0.35 * heat + 0.30 * fresh + 0.35 * relevant + runnable
             + type_bonus(item, interests) + personal)
    # v1.6 过期降权：非目录条目 >90 天再压一档、>180 天（归档）压到三成；
    # 课程/证书是目录信息不衰减（quality.stale_factor 保证）。
    from .quality import stale_factor
    return round(score * stale_factor(item, now), 4)


def rank_items(items: list[LearningItem],
               interests: list[str] | dict[str, float] | None = None,
               now: datetime | None = None,
               personal_weights: dict[str, float] | None = None
               ) -> list[tuple[LearningItem, float]]:
    scored = [(item, score_item(item, interests, now, personal_weights)) for item in items]

    def sort_key(pair):
        item, score = pair
        dt = item.published_dt()
        # 同分时按热度、发布时间决胜，避免精选列表顺序随采集顺序漂移、
        # 分数几乎相同的一批条目看起来没有区别。
        return (score, math.log10(max(0.0, safe_float(item.heat)) + 1),
                dt.timestamp() if dt else 0.0)

    return sorted(scored, key=sort_key, reverse=True)


def diverse_top(ranked: list[tuple[LearningItem, float]], top_n: int,
                max_per_source: int = 4, max_per_type: int = 6
                ) -> list[tuple[LearningItem, float]]:
    """从已排序列表里选精选 Top N，限制同一来源/同一类型的条数。

    真实数据里 GitHub 热门项目分数普遍饱和（热度+相关性双满分），
    不限额时精选 10 条会被单一来源刷屏，简报失去「聚合各处」的意义。
    被限额挡下的条目只在其他来源不够凑满 top_n 时按原序补回。
    """
    if top_n <= 0:
        return []
    picked: list[tuple[int, LearningItem, float]] = []
    deferred: list[tuple[int, LearningItem, float]] = []
    source_counts: Counter = Counter()
    type_counts: Counter = Counter()
    for idx, (item, score) in enumerate(ranked):
        if len(picked) >= top_n:
            break
        if (source_counts[item.source] >= max_per_source
                or type_counts[item.item_type] >= max_per_type):
            deferred.append((idx, item, score))
            continue
        picked.append((idx, item, score))
        source_counts[item.source] += 1
        type_counts[item.item_type] += 1
    for entry in deferred:
        if len(picked) >= top_n:
            break
        picked.append(entry)
    picked.sort(key=lambda entry: entry[0])  # 保持原评分顺序展示
    return [(item, score) for _, item, score in picked]
