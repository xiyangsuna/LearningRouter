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

from .collectors import PUBLIC_SOURCE_NAMES, collect_all
from .collectors.rss_aggregator import dedup_items
from .models import ITEM_TYPE_LABELS, SKILL_TAXONOMY, LearningItem, is_safe_http_url
from .config import config_profile as _config_profile
from .config import my_skills as _config_my_skills
from .pipeline.recommend import (BAND_LABELS, BAND_THRESHOLDS, PENALTIES,
                                 ROLE_SKILLS, WEIGHTS)
from .skills import enriched_radar, radar_non_skill, skill_gap
from .pipeline.daily_brief import load_sample_items, render_brief
from .pipeline.learning import learning_path, project_ideas
from .pipeline.route import route_defaults as _route_defaults
from .pipeline.scoring import rank_items
from .pipeline.summarize import classify_difficulty, rule_summary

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
              "modality", "credential_type", "discovery")


def item_to_public(item: LearningItem, score: float) -> dict:
    """条目转公网卡片字段；不带 extra 里的笔记/反馈等私人状态。

    meta 只透传白名单内的公开结构化字段（证书状态、岗位公司、模型下载量等）。
    """
    summary = rule_summary(item)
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
        "skills": item.skills,
        "job_skills": item.job_skills,
        "meta": {k: item.extra[k] for k in _META_KEYS if k in item.extra},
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
                    top_n: int = 10,
                    errors: dict[str, str] | None = None,
                    my_skills: list[str] | None = None,
                    profile: dict | None = None) -> dict:
    """把条目组装成公网站点数据（条目、简报、路径、频道、雷达、证书、来源健康）。"""
    items = dedup_items(public_items(items))
    top_n = max(0, int(top_n))
    ranked = rank_items(items, interests)
    cards = [item_to_public(item, score) for item, score in ranked]
    by_type = Counter(c["item_type"] for c in cards)
    channels = [{"item_type": t, "label": ITEM_TYPE_LABELS.get(t, t), "count": by_type.get(t, 0)}
                for t in ITEM_TYPE_LABELS]
    # 来源健康：每源条数 + 最近发布时间 + 本轮失败标记（降级样例也如实标注）
    health = []
    for source in sorted({c["source"] for c in cards} | set(errors or {})):
        src_cards = [c for c in cards if c["source"] == source]
        health.append({
            "source": source, "items": len(src_cards),
            "platforms": sorted({c["platform"] for c in src_cards}),
            "types": sorted({c["item_type"] for c in src_cards}),
            "latest_published_at": max((c["published_at"] for c in src_cards), default=""),
            "degraded": source in (errors or {}),
            "error": (errors or {}).get(source, "")[:200],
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
    return {
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        "data_source": data_source,
        "stats": {
            "total": len(cards),
            "sources": dict(Counter(c["source"] for c in cards)),
            "tags": dict(Counter(t for c in cards for t in c["tags"])),
            "types": dict(by_type),
            "platforms": dict(Counter(c["platform"] for c in cards)),
        },
        "channels": channels,
        "job_radar": enriched_radar(items, my_skills=my_skills),
        "skill_gap": skill_gap(items, my_skills),
        "radar_non_skill": radar_non_skill(items),
        "my_skills": list(my_skills or []),
        # 个性化推荐：公网页用同一套权重在浏览器本地计算（状态只存 localStorage）
        "profile_defaults": {
            "role": (profile or {}).get("role", ""),
            "my_skills": list((profile or {}).get("my_skills") or my_skills or []),
            "target_certs": list((profile or {}).get("target_certs") or []),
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
        },
        # 完整推荐路线：公网页用 route_defaults（岗位技能/依赖图/学时默认值）
        # 在浏览器本地按你的学习状态计算分阶段路线；path 字段保留简版兼容。
        "route_defaults": _route_defaults(),
        "route_schema": {
            "version": 2,
            "note": "v1.4 路线数据：route_defaults 提供岗位技能映射、技能依赖图、"
                    "阶段与预计学时默认值；path 保留 v1.x 简版路径字段兼容旧消费方",
            "stages": ["foundation", "core", "project", "cert", "interview"],
        },
        "certs": certs,
        "courses": [c for c in cards if c["item_type"] == "course"],
        "source_health": health,
        "brief_sections": brief_sections,
        "items": cards,
        "brief_top": cards[:top_n],
        "brief_markdown": render_brief(items, interests, top_n=top_n,
                                       my_skills=my_skills, profile=profile),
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


def collect_for_site(config: dict | None = None, sample: bool = False,
                     store=None) -> tuple[list[LearningItem], str, dict[str, str]]:
    """采集公网数据：真实采集优先，单源失败自动降级样例；无数据时离线兜底。

    返回 (条目, 数据来源说明, {源: 错误})。store 传入且有数据时优先用数据库。
    """
    if store is not None:
        items = public_items(store.all_learning_items())
        if items:
            return items, "本地数据库（公开条目）", {}
    if sample:
        return public_items(load_sample_items()), "离线样例", {}
    items, errors = collect_all(config, sources=PUBLIC_SOURCES, sample=False)
    items = public_items(items)
    if items:
        # 存活检查（顺序+限量）：课程死链自动标记、证书链接状态进站点。
        # 检查本身失败不影响站点生成（状态保持 unknown）。
        try:
            from .liveness import annotate_liveness
            annotate_liveness(items, cap=140, delay=0.12, item_types=("course", "cert"))
        except Exception:
            pass
    if not items:
        return public_items(load_sample_items()), "离线样例（联网采集无数据，自动兜底）", errors
    if errors:
        failed = "、".join(sorted(errors))
        return items, f"真实采集（{failed} 失败，已降级样例）", errors
    return items, "真实采集", {}


def build_site(config: dict | None = None, sample: bool = False, store=None,
               interests: list[str] | dict[str, float] | None = None,
               out_dir: Path | str = DEFAULT_OUT) -> dict:
    """一键生成公网站点，返回 {条目数, 数据来源, 文件路径}。"""
    items, data_source, errors = collect_for_site(config, sample=sample, store=store)
    data = build_site_data(items, interests=interests, data_source=data_source,
                           errors=errors, my_skills=_config_my_skills(config or {}),
                           profile=_config_profile(config or {}))
    files = write_site(data, out_dir)
    return {"total": data["stats"]["total"], "data_source": data_source,
            "generated_at": data["generated_at"], "files": files, "data": data}
