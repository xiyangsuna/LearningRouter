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

from .collectors import PUBLIC_SOURCE_NAMES, collect_all, collect_all_detailed
from .collectors.courses import (assign_course_primary_skill, course_skill_coverage,
                                 primary_skill_of)
from .collectors.rss_aggregator import dedup_items, tag_item
from .pipeline.quality import is_archived, quality_metrics
from .pipeline.skill_graph import build_skill_graph
from .rules import ACTIONS as RULE_ACTIONS, MATCH_KEYS as RULE_MATCH_KEYS
from .models import ITEM_TYPE_LABELS, SKILL_TAXONOMY, LearningItem, is_safe_http_url
from .config import config_profile as _config_profile
from .config import my_skills as _config_my_skills
from .pipeline.cert_recommend import recommend_certs
from .pipeline.events import cluster_events, event_metrics
from .pipeline.recommend import (BAND_LABELS, BAND_THRESHOLDS, PENALTIES,
                                 REVIEW_INTERVAL_DAYS, ROLE_SKILLS,
                                 SELF_RATING_BANDS, WEIGHTS, build_profile)
from .skills import enriched_radar, radar_non_skill, radar_regions, region_of, skill_gap
from .pipeline.daily_brief import load_sample_items, render_brief
from .pipeline.learning import learning_path, project_ideas
from .pipeline.route import build_route, route_defaults as _route_defaults
from .pipeline.scoring import diverse_top, rank_items
from .pipeline.summarize import classify_difficulty, rule_summary
from .pipeline.weekly import build_weekly

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs"
TEMPLATE = Path(__file__).resolve().parent / "web" / "public.html"
PUBLIC_SOURCES = list(PUBLIC_SOURCE_NAMES)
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


_META_KEYS = ("language", "repo", "version", "server_name", "transport", "status",
              "code", "issuer", "level", "validity", "replaced_by", "official_url",
              "free", "curated", "duration_minutes", "company", "location", "remote",
              "salary", "model_id", "likes", "downloads", "pipeline_tag",
              "arxiv_id", "channel", "node", "subreddit",
              # Phase B：存活状态 / 模型结构化字段 / 备考映射
              "liveness_status", "liveness_checked_at", "liveness_http_status",
              "model_kind", "context_length", "price_prompt_per_1m",
              "price_completion_per_1m", "local_runnable", "sizes", "pulls",
              "modality", "credential_type", "discovery",
              # v1.5：地区 / 课程主技能证据
              "region", "source_platform", "primary_skill",
              "primary_skill_evidence", "skill_confidence", "targeted_skill",
              "seed_primary", "seed_skills",
              # v1.6：摘要回填记录 / 打标先验（质量透明）
              "summary_fetch", "tag_priors")


def item_to_public(item: LearningItem, score: float) -> dict:
    """条目转公网卡片字段；不带 extra 里的笔记/反馈等私人状态。

    meta 只透传白名单内的公开结构化字段（证书状态、岗位公司、模型下载量等）。
    """
    summary = rule_summary(item)
    meta = {k: item.extra[k] for k in _META_KEYS if k in item.extra}
    skills = list(item.skills or [])
    if item.item_type == "course":
        primary = primary_skill_of(item)
        if primary:
            meta.setdefault("primary_skill", primary)
            skills = [primary, *[s for s in skills if s != primary]]
    if item.item_type == "job":
        meta.setdefault("region", region_of(item))
    from .pipeline.quality import age_days
    age = age_days(item)
    fetch = (item.extra or {}).get("summary_fetch") or {}
    summary_status = "ok" if item.summary.strip() else str(fetch.get("status") or "missing")
    return {
        "id": item.id,
        "title": item.title,
        "url": item.url,
        "source": item.source,
        "source_type": item.source_type,
        "platform": item.platform,
        "item_type": item.item_type,
        "item_type_label": ITEM_TYPE_LABELS.get(item.item_type, item.item_type),
        "author": item.author,
        "tags": item.tags,
        "skills": skills,
        "job_skills": item.job_skills,
        "meta": meta,
        "difficulty": classify_difficulty(item),
        "score": score,
        "heat": item.heat,
        "published_at": item.published_at,
        "summary": item.summary,
        "summary_status": summary_status,
        "archived": is_archived(item),
        "age_days": round(age, 1) if age is not None else None,
        # 公网阅读器只给摘录 + 原文链接（全文只存本地仪表盘，不再分发）
        "excerpt": (item.summary or summary["one_liner"] or "")[:400],
        "one_liner": summary["one_liner"],
        "key_points": summary["key_points"],
        "why": summary["why"],
        "prerequisites": summary["prerequisites"],
    }


def shanghai_date(generated_at: str | None = None) -> str:
    """把生成时间换算成 Asia/Shanghai 日期（简报日期口径，避免 UTC 差一天）。"""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    if generated_at:
        try:
            dt = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
        except Exception:
            pass
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def brief_payload_from_site_data(data: dict) -> dict:
    """从一份站点数据（build_site_data 产物）抽出要入库的简报字段。

    简报存后端数据库（briefs 表），不再塞进仓库文件；日期按
    Asia/Shanghai 口径（见 shanghai_date），与 data[\"brief_date\"] 一致。
    """
    top = []
    for i in data.get("brief_top", [])[:10]:
        top.append({k: i.get(k) for k in
                    ("title", "url", "platform", "source", "one_liner", "why", "score")})
    date = data.get("brief_date") or shanghai_date(data.get("generated_at"))
    return {
        "date": date,
        "generated_at": data.get("generated_at") or "",
        "title": f"每日学习简报 · {date}",
        "top": top,
        "markdown": data.get("brief_markdown", ""),
        "job_radar": data.get("job_radar", []),
    }


def save_site_brief(store, data: dict, source: str = "site") -> dict:
    """把站点数据里的当天简报写入数据库 briefs 表，返回入库后的记录。"""
    payload = brief_payload_from_site_data(data)
    return store.save_brief(
        payload["date"], payload["markdown"], title=payload["title"],
        top=payload["top"], job_radar=payload["job_radar"],
        generated_at=payload["generated_at"], source=source)


def build_site_data(items: list[LearningItem],
                    interests: list[str] | dict[str, float] | None = None,
                    data_source: str = "离线样例",
                    generated_at: str | None = None,
                    top_n: int = 10,
                    errors: dict[str, str] | None = None,
                    my_skills: list[str] | None = None,
                    profile: dict | None = None,
                    collection_stats: dict | None = None,
                    health_history: dict | None = None,
                    store=None) -> dict:
    """把条目组装成公网站点数据（条目、简报、路径、频道、雷达、证书、来源健康）。"""
    items = dedup_items(public_items(items))
    # v1.6：用最新打标规则重打标（旧库条目也受益），课程主技能按严格规则重算
    for item in items:
        tag_item(item)
        if item.item_type == "course":
            assign_course_primary_skill(item)
    top_n = max(0, int(top_n))
    ranked = rank_items(items, interests)
    cards = [item_to_public(item, score) for item, score in ranked]
    events, item_event = cluster_events(items)
    event_by_id = {e["id"]: e for e in events}
    for card in cards:
        event_id = item_event.get(card["id"], "")
        card["event_id"] = event_id
        card["event_count"] = event_by_id.get(event_id, {}).get("count", 1)
    if health_history is None and store is not None:
        try:
            health_history = store.source_health_history(days=14)
        except Exception:
            health_history = {}
    health_history = health_history or {}
    if collection_stats:
        from datetime import date, timedelta
        today = date.today()
        window = [(today - timedelta(days=13 - i)).isoformat() for i in range(14)]
        for source, stat in collection_stats.items():
            hist = health_history.setdefault(source, [
                {"day": d, "attempts": 0, "successes": 0, "items": 0,
                 "latency_ms": 0, "success": None, "error": ""} for d in window])
            entry = next((h for h in hist if h["day"] == today.isoformat()), None)
            if entry is None:
                entry = {"day": today.isoformat()}
                hist.append(entry)
            entry.update({"attempts": 1, "successes": int(bool(stat.get("ok"))),
                          "items": int(stat.get("count") or 0),
                          "latency_ms": float(stat.get("latency_ms") or 0),
                          "success": bool(stat.get("ok")),
                          "error": str(stat.get("error") or "")[:200]})
    by_type = Counter(c["item_type"] for c in cards)
    channels = [{"item_type": t, "label": ITEM_TYPE_LABELS.get(t, t), "count": by_type.get(t, 0)}
                for t in ITEM_TYPE_LABELS]
    # 来源健康：每源条数 + 最近发布时间 + 本轮失败标记（降级样例也如实标注）
    health = []
    for source in sorted({c["source"] for c in cards} | set(errors or {})
                         | set(health_history) | set(collection_stats or {})):
        src_cards = [c for c in cards if c["source"] == source]
        hist = health_history.get(source, [])
        recent = [h for h in hist[-7:] if h.get("attempts")]
        attempts = sum(int(h.get("attempts") or 0) for h in recent)
        successes = sum(int(h.get("successes") or 0) for h in recent)
        streak = 0
        for h in reversed(hist):
            if not h.get("attempts"):
                continue
            if not h.get("successes"):
                streak += 1
            else:
                break
        stat = (collection_stats or {}).get(source, {})
        health.append({
            "source": source, "items": len(src_cards),
            "platforms": sorted({c["platform"] for c in src_cards}),
            "types": sorted({c["item_type"] for c in src_cards}),
            "latest_published_at": max((c["published_at"] for c in src_cards), default=""),
            "degraded": source in (errors or {}),
            "error": (errors or {}).get(source, "")[:200],
            "history": hist,
            "success_rate_7d": round(successes / attempts, 3) if attempts else None,
            "attempts_7d": attempts,
            "failure_streak_days": streak,
            "last_latency_ms": float(stat.get("latency_ms") or (hist[-1].get("latency_ms") if hist else 0) or 0),
        })
    cert_by_id = {i.id: i for i in items}
    certs = []
    for c in cards:
        if c["item_type"] != "cert":
            continue
        src = cert_by_id.get(c["id"])
        extra = (src.extra if src else {}) or {}
        certs.append({
            "id": c["id"],
            "name": c["meta"].get("cert_name") or c["title"], "title": c["title"],
            "url": c["url"], "issuer": c["meta"].get("issuer", c["platform"]),
            "code": c["meta"].get("code", ""), "level": c["meta"].get("level", ""),
            "validity": c["meta"].get("validity", ""),
            "status": c["meta"].get("status", "active"),
            "replaced_by": c["meta"].get("replaced_by", ""),
            "skills": c["skills"],
            "liveness": {"status": extra.get("liveness_status", "unknown"),
                         "checked_at": extra.get("liveness_checked_at", ""),
                         "http_status": extra.get("liveness_http_status")},
            "prep_courses": extra.get("prep_courses") or [],
        })
    brief_sections = {}
    for item_type in ITEM_TYPE_LABELS:
        section = [c for c in cards if c["item_type"] == item_type][:3]
        if section:
            brief_sections[item_type] = section
    card_by_id = {c["id"]: c for c in cards}
    default_profile = {"role": (profile or {}).get("role", ""),
                       "my_skills": list((profile or {}).get("my_skills") or my_skills or []),
                       "target_certs": list((profile or {}).get("target_certs") or []),
                       "self_ratings": dict((profile or {}).get("self_ratings") or {})}
    radar_all = enriched_radar(items, my_skills=my_skills)
    try:
        built = build_profile(items, profile=default_profile, radar=radar_all)
        cert_recommendations = recommend_certs(items, built=built, certs=certs, radar=radar_all)
        route = build_route(items, profile=default_profile, radar=radar_all, certs=certs)
        weekly = build_weekly(items, built=built, radar=radar_all, route=route, health=health)
        skill_graph = build_skill_graph(items, profile=default_profile,
                                        radar=radar_all, route=route, built=built)
    except Exception:
        cert_recommendations, weekly, skill_graph = [], {}, {}
    quality = quality_metrics(items)
    quality["course_skill_coverage"] = course_skill_coverage(items)
    generated_at = generated_at or datetime.now(timezone.utc).isoformat()
    brief_date = shanghai_date(generated_at)
    return {
        "generated_at": generated_at,
        "brief_date": brief_date,
        "data_source": data_source,
        "stats": {
            "total": len(cards),
            "sources": dict(Counter(c["source"] for c in cards)),
            "tags": dict(Counter(t for c in cards for t in c["tags"])),
            "types": dict(by_type),
            "platforms": dict(Counter(c["platform"] for c in cards)),
            "archived": quality["archived_over_180d"],
            "stale": quality["stale_over_90d"],
        },
        # v1.6 数据质量与技能图谱
        "quality": quality,
        "skill_graph": skill_graph,
        "rules_defaults": {
            "actions": list(RULE_ACTIONS),
            "match_keys": list(RULE_MATCH_KEYS),
            "channels": list(ITEM_TYPE_LABELS),
            "defaults": [],
            "note": "规则存浏览器 localStorage（公网）或 rules.json（本地）；"
                    "优先级 mute-source > hide > pin > tag",
        },
        "channels": channels,
        "job_radar": radar_all,
        "radar_regions": radar_regions(items, my_skills=my_skills),
        "skill_gap": skill_gap(items, my_skills),
        "radar_non_skill": radar_non_skill(items),
        "events": events,
        "event_metrics": event_metrics(items, events),
        "cert_recommendations": cert_recommendations,
        "weekly": weekly,
        "health_history": health_history,
        "review_defaults": {"interval_days": list(REVIEW_INTERVAL_DAYS)},
        "course_skill_coverage": course_skill_coverage(items),
        "my_skills": list(my_skills or []),
        # 个性化推荐：公网页用同一套权重在浏览器本地计算（状态只存 localStorage）
        "profile_defaults": {
            "role": (profile or {}).get("role", ""),
            "my_skills": list((profile or {}).get("my_skills") or my_skills or []),
            "target_certs": list((profile or {}).get("target_certs") or []),
            "self_ratings": dict((profile or {}).get("self_ratings") or {}),
            "roles": list(ROLE_SKILLS),
            "role_skills": ROLE_SKILLS,
            "skills": list(SKILL_TAXONOMY),
            "cert_options": [c["code"] for c in certs if c.get("code")
                             and not c.get("retired") and c.get("status") != "retired"],
        },
        "recommendation_config": {
            "weights": WEIGHTS, "penalties": PENALTIES,
            "band_thresholds": list(BAND_THRESHOLDS), "band_labels": list(BAND_LABELS),
            "mastery_half_life_days": 90,
            "review_favorite_days": 7, "review_completed_days": 14,
            "review_interval_days": list(REVIEW_INTERVAL_DAYS),
            "self_rating_bands": {k: list(v) for k, v in SELF_RATING_BANDS.items()},
        },
        # 完整推荐路线：公网页用 route_defaults（岗位技能/依赖图/学时默认值）
        # 在浏览器本地按你的学习状态计算分阶段路线；path 字段保留简版兼容。
        "route_defaults": _route_defaults(),
        "route_schema": {
            "version": 4,
            "note": "v1.6 路线数据：route_defaults 提供岗位技能映射、技能依赖图、"
                    "阶段与预计学时默认值；课程步要求主技能命中（Security/Backend/Data "
                    "需标题证据）；归档与规则隐藏条目不进路线；"
                    "path 保留 v1.x 简版路径字段兼容旧消费方",
            "stages": ["foundation", "core", "project", "cert", "interview"],
        },
        "certs": certs,
        "courses": [c for c in cards if c["item_type"] == "course"],
        "source_health": health,
        "brief_sections": brief_sections,
        "items": cards,
        # 精选与简报一致：排除归档与岗位、同源限额，避免单一来源刷屏
        "brief_top": [card_by_id[item.id]
                      for item, _ in diverse_top(
                          [(i, sc) for i, sc in ranked
                           if i.item_type != "job" and not is_archived(i)],
                          top_n)
                      if item.id in card_by_id],
        "brief_markdown": render_brief(items, interests, top_n=top_n,
                                       today=brief_date,
                                       my_skills=my_skills, profile=profile),
        # 简报历史存后端数据库（briefs 表），网站调 /api/briefs 读；
        # data.json 只带当天 brief_top/brief_markdown 作接口不可用时的回退。
        "project_ideas": project_ideas(items),
        # 公网页面只展示前 20 步，避免路径过长；完整路径本地 CLI 生成
        "path": learning_path(items, interests=list(interests) if interests else None,
                              gap_skills=[g["skill"] for g in skill_gap(items, my_skills)])[:20],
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


def collect_for_site_detailed(config: dict | None = None, sample: bool = False,
                              store=None):
    """采集公网数据并返回每源统计：(条目, 来源说明, 错误, 统计)。"""
    if store is not None:
        items = public_items(store.all_learning_items())
        if items:
            return items, "本地数据库（公开条目）", {}, {}
    if sample:
        return public_items(load_sample_items()), "离线样例", {}, {}
    items, errors, stats = collect_all_detailed(config, sources=PUBLIC_SOURCES, sample=False)
    items = public_items(items)
    if items:
        # v1.6 摘要回填：无摘要条目抓 meta/首段（robots+限速，失败记原因）
        try:
            from .fulltext import backfill_summaries
            backfill_summaries(items, cap=160)
        except Exception:
            pass
        # 存活检查（顺序+限量）：定向/种子课程优先，保证路线主课程被查到。
        items.sort(key=lambda i: (0 if i.item_type == "course" and (
            i.extra.get("targeted_skill") or i.extra.get("curated")) else 1))
        try:
            from .liveness import annotate_liveness
            annotate_liveness(items, cap=220, delay=0.12, item_types=("course", "cert"))
        except Exception:
            pass
    if not items:
        return public_items(load_sample_items()), "离线样例（联网采集无数据，自动兜底）", errors, stats
    if errors:
        failed = "、".join(sorted(errors))
        return items, f"真实采集（{failed} 失败，已降级样例）", errors, stats
    return items, "真实采集", {}, stats


def collect_for_site(config: dict | None = None, sample: bool = False,
                     store=None) -> tuple[list[LearningItem], str, dict[str, str]]:
    """采集公网数据：真实采集优先，单源失败自动降级样例；无数据时离线兜底。

    返回 (条目, 数据来源说明, {源: 错误})。store 传入且有数据时优先用数据库。
    """
    items, data_source, errors, _ = collect_for_site_detailed(config, sample=sample, store=store)
    return items, data_source, errors


def build_site(config: dict | None = None, sample: bool = False, store=None,
               interests: list[str] | dict[str, float] | None = None,
               out_dir: Path | str = DEFAULT_OUT) -> dict:
    """一键生成公网站点，返回 {条目数, 数据来源, 文件路径}。"""
    items, data_source, errors, stats = collect_for_site_detailed(
        config, sample=sample, store=store)
    data = build_site_data(items, interests=interests, data_source=data_source,
                           errors=errors, my_skills=_config_my_skills(config or {}),
                           profile=_config_profile(config or {}),
                           collection_stats=stats, store=store)
    files = write_site(data, out_dir)
    return {"total": data["stats"]["total"], "data_source": data_source,
            "generated_at": data["generated_at"], "files": files, "data": data}
