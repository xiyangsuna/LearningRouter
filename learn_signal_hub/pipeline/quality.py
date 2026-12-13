"""数据质量：摘要/打标覆盖率、过期降权与归档（v1.6）。

审计基线（2026-12-13，704 条）：96 条无摘要、118 条无技能标签、
37 条超过 90 天仍在信息流。本模块提供：
- age_days / is_archived：>180 天归档（课程/证书目录豁免），
  归档条目退出默认信息流与简报，仍可通过「含归档」开关搜到；
- stale_factor：>90 天的非目录条目在排序中降权（新鲜度之外再压一档）；
- quality_metrics：摘要覆盖率（含抓取失败有记录）、打标覆盖率、
  过期/归档计数、课程主技能覆盖——站点 data.json 与 CLI quality 共用。
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..models import LearningItem

STALE_DAYS = 90          # 超过该天数：信息流排序降权
ARCHIVE_DAYS = 180       # 超过该天数：归档（退出默认信息流/简报）
CATALOG_TYPES = ("course", "cert")  # 目录型条目不衰减、不归档


def _published_dt(item) -> datetime | None:
    if hasattr(item, "published_dt"):
        return item.published_dt()
    text = str((item or {}).get("published_at") or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _type_of(item) -> str:
    if isinstance(item, dict):
        return str(item.get("item_type") or "")
    return str(getattr(item, "item_type", "") or "")


def age_days(item, now: datetime | None = None) -> float | None:
    """条目年龄（天）；无发布日期返回 None（不假装过期）。"""
    dt = _published_dt(item)
    if dt is None:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - dt).total_seconds() / 86400)


def is_catalog(item) -> bool:
    return _type_of(item) in CATALOG_TYPES


def is_archived(item, now: datetime | None = None) -> bool:
    """归档判定：非目录条目且年龄 >180 天。无日期不归档。"""
    if is_catalog(item):
        return False
    age = age_days(item, now)
    return age is not None and age > ARCHIVE_DAYS


def is_stale(item, now: datetime | None = None) -> bool:
    if is_catalog(item):
        return False
    age = age_days(item, now)
    return age is not None and age > STALE_DAYS


def stale_factor(item, now: datetime | None = None) -> float:
    """排序降权系数：>90 天压到 0.55，>180 天（归档）压到 0.3，目录恒 1。"""
    if is_catalog(item):
        return 1.0
    age = age_days(item, now)
    if age is None:
        return 1.0
    if age > ARCHIVE_DAYS:
        return 0.3
    if age > STALE_DAYS:
        return 0.55
    return 1.0


def split_archived(items, now: datetime | None = None):
    """拆分 (活跃, 归档) 两组，保序。"""
    active, archived = [], []
    for item in items or []:
        (archived if is_archived(item, now) else active).append(item)
    return active, archived


def _summary_of(item) -> str:
    if isinstance(item, dict):
        return str(item.get("summary") or "")
    return str(getattr(item, "summary", "") or "")


def _skills_of(item) -> list:
    if isinstance(item, dict):
        return list(item.get("skills") or [])
    return list(getattr(item, "skills", []) or [])


def _summary_fetch_of(item) -> dict:
    if isinstance(item, dict):
        extra = item.get("extra") or item.get("meta") or {}
        fetch = extra.get("summary_fetch") or {}
        if isinstance(fetch, dict) and fetch:
            return fetch
        status = str(item.get("summary_status") or "")
        return {"status": status} if status else {}
    extra = getattr(item, "extra", {}) or {}
    fetch = extra.get("summary_fetch") or {}
    return fetch if isinstance(fetch, dict) else {}


def quality_metrics(items, now: datetime | None = None) -> dict:
    """数据质量指标（before/after 对比与站点质量面板共用同一口径）。

    摘要口径：有摘要 OR 有抓取失败记录（summary_fetch.status 非 ok 的
    失败/robots/http 错误）都算「有交代」；两者皆无才算缺口。
    """
    items = list(items or [])
    total = len(items)
    with_summary = sum(1 for i in items if _summary_of(i).strip())
    fetch_recorded = sum(
        1 for i in items
        if not _summary_of(i).strip()
        and str(_summary_fetch_of(i).get("status") or "") not in ("", "ok"))
    with_skills = sum(1 for i in items if _skills_of(i))
    stale = sum(1 for i in items if is_stale(i, now))
    archived = sum(1 for i in items if is_archived(i, now))
    undated = sum(1 for i in items if age_days(i, now) is None)
    untagged_by_type: dict[str, int] = {}
    for i in items:
        if not _skills_of(i):
            untagged_by_type[_type_of(i)] = untagged_by_type.get(_type_of(i), 0) + 1
    def _pct(n):
        return round(n / total, 4) if total else 0.0
    return {
        "total": total,
        "with_summary": with_summary,
        "summary_fetch_recorded": fetch_recorded,
        "summary_accounted": with_summary + fetch_recorded,
        "summary_coverage": _pct(with_summary),
        "summary_accounted_coverage": _pct(with_summary + fetch_recorded),
        "missing_summary": total - with_summary - fetch_recorded,
        "with_skills": with_skills,
        "tagging_coverage": _pct(with_skills),
        "untagged": total - with_skills,
        "untagged_by_type": untagged_by_type,
        "stale_over_90d": stale,
        "archived_over_180d": archived,
        "undated": undated,
        "stale_days": STALE_DAYS,
        "archive_days": ARCHIVE_DAYS,
    }


def annotate_quality(items: list[LearningItem],
                     now: datetime | None = None) -> list[LearningItem]:
    """给条目写 extra.quality（age_days/archived/stale），站点与 API 共用。"""
    for item in items or []:
        age = age_days(item, now)
        item.extra["quality"] = {
            "age_days": round(age, 1) if age is not None else None,
            "stale": is_stale(item, now),
            "archived": is_archived(item, now),
        }
    return items
