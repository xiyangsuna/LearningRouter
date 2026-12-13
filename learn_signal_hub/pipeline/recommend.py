"""个性化推荐：根据你的学习情况（掌握度/兴趣/路径/证书目标）推荐下一步学什么。

算法（与公网静态页 JS 实现逐项对齐，见 web/public.html 的 RECOMMEND_CORE）：
  画像 = 技能掌握度（学完强证据、已读弱证据、收藏只算兴趣不算掌握，90 天半衰期）
       + 兴趣权重（收藏/已读/学完/反馈为正，不感兴趣为负）+ 目标岗位/目标证书
  分数 = 差距契合 + 下一步难度契合 + 兴趣契合 + 路径契合 + 证书契合
       + 新鲜度 + 热度 − 跳过相似惩罚 − 多样性惩罚（贪心重排）
每条推荐都带中文理由，理由是数据不是文案：由命中的分量生成，可测试。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from ..models import SKILL_TAXONOMY, normalize_url, safe_float
from ..skills import job_radar

# 权重（JS 端 RECOMMEND_WEIGHTS 必须一致，parity 测试守卫）
WEIGHTS = {"gap": 0.30, "next_step": 0.24, "interest": 0.16, "path": 0.12,
           "cert": 0.12, "freshness": 0.08, "popularity": 0.10}
PENALTIES = {"skip_similar": 0.22, "diversity": 0.18, "too_easy": 0.10, "too_hard": 0.14}
MASTERY_HALF_LIFE_DAYS = 90.0
EXPLICIT_SKILL_EVIDENCE = 0.60
COMPLETED_EVIDENCE = {"course": 0.45, "default": 0.38}
READ_EVIDENCE = 0.12
DIFFICULTY_MULTIPLIER = (0.8, 1.0, 1.15)
BAND_THRESHOLDS = (0.15, 0.40, 0.70)
BAND_LABELS = ("未接触", "入门", "进阶", "熟练")
DESIRED_DIFFICULTY = (0, 1, 2, 2)
NEXT_STEP_TABLE = {-2: 0.12, -1: 0.45, 0: 1.0, 1: 0.28, 2: 0.05}
DIFFICULTY_ORDER = {"入门": 0, "进阶": 1, "高级": 2}
REVIEW_INTERVAL_DAYS = (1, 3, 7, 14, 30)
SELF_RATING_BANDS = {"不会": (0.0, 0.14), "了解": (0.15, 0.69), "熟练": (0.70, 0.98)}
SELF_RATING_ALIASES = {"none": "不会", "basic": "了解", "proficient": "熟练",
                       "不会": "不会", "了解": "了解", "熟练": "熟练"}
LEARNABLE_TYPES = ("news", "paper", "project", "course", "tool", "video")
NOISE_SKILLS = {"Course", "Video", "Project", "Paper", "English", "Math",
                "Tool", "Career", "Discussion",
                "Communication", "Teamwork", "Leadership", "Presentation",
                "Documentation", "Chinese", "Writing"}

ROLE_SKILLS = {
    "Agent 开发工程师": ["Agent", "RAG", "LLM", "Python", "Eval", "MCP"],
    "AI 应用开发": ["AI", "LLM", "Prompt", "RAG", "Python", "Backend", "Eval"],
    "Java 开发": ["Java", "Backend", "Data", "DevOps", "Security"],
    "Java后端": ["Java", "Backend", "Data", "DevOps", "Security"],
    "FDE": ["FDE", "Agent", "LLM", "Backend", "Eval", "DevOps", "Security"],
    "AI产品经理": ["AI", "LLM", "Prompt", "Eval", "Data"],
    "前端开发": ["Frontend", "Backend"],
    "数据工程师": ["Data", "Python", "Backend", "DevOps"],
}
_HALF_LIFE_DAYS = {"course": 90.0, "cert": 180.0, "job": 21.0, "paper": 21.0}
_DIFFICULTY_HINTS = {
    "入门": ["入门", "beginner", "getting started", "教程", "tutorial", "基础"],
    "进阶": ["实战", "advanced", "深入", "架构", "原理", "production"],
    "高级": ["论文", "paper", "arxiv", "研究", "research", "证明"],
}


def _round4(value: float) -> float:
    return round(float(value), 4)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _parse_dt(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _difficulty_of(view: dict) -> int:
    label = str(view.get("difficulty") or "")
    if label in DIFFICULTY_ORDER:
        return DIFFICULTY_ORDER[label]
    if view.get("source_type") == "paper":
        return 2
    text = f"{view.get('title', '')} {view.get('summary', '')}".lower()
    for name in ("高级", "进阶", "入门"):
        if any(h in text for h in _DIFFICULTY_HINTS[name]):
            return DIFFICULTY_ORDER[name]
    return 1


def _normalize_review(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    try:
        idx = int(raw.get("interval_idx", raw.get("review_interval_idx", 0)) or 0)
    except (TypeError, ValueError):
        idx = 0
    return {
        "interval_idx": max(0, min(len(REVIEW_INTERVAL_DAYS) - 1, idx)),
        "due_at": str(raw.get("due_at") or raw.get("review_due_at") or ""),
        "last_at": str(raw.get("last_at") or raw.get("review_last_at") or ""),
        "count": max(0, int(safe_float(raw.get("count", raw.get("review_count", 0))))),
        "lapses": max(0, int(safe_float(raw.get("lapses", raw.get("review_lapses", 0))))),
        "last_result": str(raw.get("last_result") or raw.get("review_last_result") or ""),
    }


def _state_of(view: dict, state_map: dict | None) -> dict:
    state: dict = {}
    extra = view.get("extra") or {}
    raw = view.get("state") or extra.get("state") or {}
    if isinstance(raw, dict):
        state.update(raw)
    for key in ("favorite", "read", "completed", "skipped"):
        if key in view:
            state[key] = bool(view[key])
        elif key in extra:
            state[key] = bool(extra[key])
    if "feedback" in view:
        state["feedback"] = view["feedback"]
    elif "feedback" in extra:
        state["feedback"] = extra["feedback"]
    for key in ("favorite_at", "read_at", "completed_at", "skipped_at",
                "state_updated_at", "updated_at"):
        value = view.get(key) or extra.get(key) or state.get(key)
        if value:
            state[key] = value
    review_raw = {}
    for source in (state.get("review"), view.get("review"), extra.get("review")):
        if isinstance(source, dict):
            review_raw.update(source)
    for key in ("review_interval_idx", "review_due_at", "review_last_at",
                "review_count", "review_lapses", "review_last_result"):
        if key in view:
            review_raw[key] = view[key]
        elif key in extra:
            review_raw[key] = extra[key]
        elif key in state:
            review_raw[key] = state[key]
    if state_map:
        override = state_map.get(view["id"]) or state_map.get(view.get("url", "")) or {}
        if isinstance(override, dict):
            state.update(override)
            if isinstance(override.get("review"), dict):
                review_raw.update(override["review"])
            for key in ("review_interval_idx", "review_due_at", "review_last_at",
                        "review_count", "review_lapses", "review_last_result"):
                if key in override:
                    review_raw[key] = override[key]
    return {
        "favorite": bool(state.get("favorite")),
        "read": bool(state.get("read")),
        "completed": bool(state.get("completed")),
        "skipped": bool(state.get("skipped")),
        "feedback": max(-1.0, min(1.0, safe_float(state.get("feedback")))),
        "favorite_at": state.get("favorite_at", ""),
        "read_at": state.get("read_at", ""),
        "completed_at": state.get("completed_at", ""),
        "skipped_at": state.get("skipped_at", ""),
        "updated_at": state.get("updated_at") or state.get("state_updated_at", ""),
        "review": _normalize_review(review_raw),
    }


def normalize_self_rating(value) -> str:
    return SELF_RATING_ALIASES.get(str(value or "").strip().lower(),
                                   SELF_RATING_ALIASES.get(str(value or "").strip(), ""))


def calibrate_mastery(evidence_mastery: float, self_rating: str = "") -> tuple[float, str]:
    """自评校准：自评给掌握度封顶/托底，并返回可展示的来源说明。"""
    rating = normalize_self_rating(self_rating)
    evidence = _clamp(evidence_mastery, 0, 0.98)
    evidence_band = BAND_LABELS[band_of(evidence)]
    if not rating:
        return _round4(evidence), f"行为证据{evidence_band}"
    low, high = SELF_RATING_BANDS[rating]
    calibrated = _clamp(evidence, low, high)
    conflict = "（待验证）" if (rating == "熟练" and evidence < BAND_THRESHOLDS[0]) or \
        (rating == "不会" and evidence >= BAND_THRESHOLDS[2]) else ""
    return _round4(calibrated), f"自评{rating} · 行为证据{evidence_band}{conflict}"


def review_schedule(state: dict, now: datetime | None = None) -> dict | None:
    """由完成状态推导 SRS 排期；旧状态无 due_at 时按学完+1天补排。"""
    if not state.get("completed"):
        return None
    review = _normalize_review(state.get("review"))
    due = _parse_dt(review["due_at"])
    if due is None:
        completed = _parse_dt(state.get("completed_at") or state.get("updated_at"))
        if completed is None:
            return None
        from datetime import timedelta
        due = completed + timedelta(days=REVIEW_INTERVAL_DAYS[review["interval_idx"]])
        review = {**review, "due_at": due.isoformat()}
    now = now or datetime.now(timezone.utc)
    return {**review, "due": due <= now,
            "interval_days": REVIEW_INTERVAL_DAYS[review["interval_idx"]],
            "overdue_days": max(0, (now - due).days)}


def next_review_state(state: dict, remembered: bool, at: datetime | None = None) -> dict:
    """SRS 状态转移（与站点 JS 同一阶梯）：记得进档，忘了回 1 天。"""
    at = at or datetime.now(timezone.utc)
    review = _normalize_review((state or {}).get("review"))
    if remembered:
        idx = min(review["interval_idx"] + 1, len(REVIEW_INTERVAL_DAYS) - 1)
        lapses = review["lapses"]
        result = "remembered"
    else:
        idx = 0
        lapses = review["lapses"] + 1
        result = "forgot"
    from datetime import timedelta
    return {"interval_idx": idx, "interval_days": REVIEW_INTERVAL_DAYS[idx],
            "due_at": (at + timedelta(days=REVIEW_INTERVAL_DAYS[idx])).isoformat(),
            "last_at": at.isoformat(), "count": review["count"] + 1,
            "lapses": lapses, "last_result": result}


def item_view(item, state_map: dict | None = None) -> dict:
    """LearningItem / 站点 dict / DB dict → 推荐引擎统一视图。"""
    if isinstance(item, dict):
        data = dict(item)
        extra = dict(data.get("extra") or data.get("meta") or {})
        view = {
            "id": str(data.get("id") or ""),
            "title": str(data.get("title") or ""),
            "url": str(data.get("url") or ""),
            "source": str(data.get("source") or ""),
            "source_type": str(data.get("source_type") or ""),
            "platform": str(data.get("platform") or data.get("source") or ""),
            "item_type": str(data.get("item_type") or "news"),
            "summary": str(data.get("summary") or ""),
            "tags": list(data.get("tags") or []),
            "skills": [x for x in (data.get("skills") or []) if x not in NOISE_SKILLS],
            "job_skills": list(data.get("job_skills") or []),
            "difficulty": data.get("difficulty") or "",
            "score": safe_float(data.get("score")),
            "heat": safe_float(data.get("heat")),
            "published_at": str(data.get("published_at") or ""),
            "extra": extra,
            "state": data.get("state") or {},
        }
        for key in ("favorite", "read", "completed", "skipped", "feedback",
                    "favorite_at", "read_at", "completed_at", "skipped_at",
                    "state_updated_at", "review_interval_idx", "review_due_at",
                    "review_last_at", "review_count", "review_lapses",
                    "review_last_result", "review"):
            if key in data:
                view[key] = data[key]
    else:
        view = {
            "id": item.id, "title": item.title, "url": item.url,
            "source": item.source, "source_type": item.source_type,
            "platform": item.platform or item.source,
            "item_type": item.item_type, "summary": item.summary,
            "tags": list(item.tags or []),
            "skills": [x for x in (item.skills or []) if x not in NOISE_SKILLS],
            "job_skills": list(item.job_skills or []),
            "difficulty": "", "score": 0.0, "heat": safe_float(item.heat),
            "published_at": item.published_at or "",
            "extra": dict(item.extra or {}), "state": {},
        }
    if not view["id"]:
        from ..models import LearningItem
        view["id"] = LearningItem(title=view["title"], url=view["url"]).id
    view["difficulty_idx"] = _difficulty_of(view)
    view["difficulty"] = ("入门", "进阶", "高级")[view["difficulty_idx"]]
    view["state"] = _state_of(view, state_map)
    return view


def _views(items, state_map=None) -> list[dict]:
    return [item_view(i, state_map) for i in (items or [])]


def _decay(at: str, now: datetime) -> float:
    dt = _parse_dt(at)
    if dt is None:
        return 1.0
    days = max(0.0, (now - dt).total_seconds() / 86400)
    return 0.5 ** (days / MASTERY_HALF_LIFE_DAYS)


def band_of(mastery: float) -> int:
    if mastery < BAND_THRESHOLDS[0]:
        return 0
    if mastery < BAND_THRESHOLDS[1]:
        return 1
    if mastery < BAND_THRESHOLDS[2]:
        return 2
    return 3


def _normalize_profile(profile: dict | None) -> dict:
    profile = profile or {}
    def _list(value):
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return [str(v).strip() for v in (value or []) if str(v).strip()]
    ratings = {}
    raw_ratings = profile.get("self_ratings") or {}
    if isinstance(raw_ratings, dict):
        for skill, rating in raw_ratings.items():
            value = normalize_self_rating(rating)
            if value and str(skill).strip():
                ratings[str(skill).strip()] = value
    return {"role": str(profile.get("role") or "").strip(),
            "my_skills": _list(profile.get("my_skills")),
            "target_certs": _list(profile.get("target_certs")),
            "self_ratings": ratings,
            "onboarded": bool(profile.get("onboarded"))}


def _radar_rows(items, views, radar) -> list[dict]:
    if radar:
        return [{"skill": str(r.get("skill")), "mentions": int(r.get("mentions") or 0),
                 "share": safe_float(r.get("share"))} for r in radar if r.get("skill")]
    learnable = [i for i in (items or []) if not isinstance(i, dict)]
    if learnable:
        return job_radar(learnable, top_n=50)
    jobs = [v for v in views if v["item_type"] == "job"]
    if not jobs:
        return []
    counts: dict[str, int] = {}
    for view in jobs:
        for skill in set(view["job_skills"] or view["skills"]):
            counts[skill] = counts.get(skill, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:50]
    return [{"skill": s, "mentions": n, "share": round(n / len(jobs), 3)} for s, n in ranked]


def build_profile(items, state_map: dict | None = None, profile: dict | None = None,
                  radar=None, now: datetime | None = None) -> dict:
    """由条目状态 + 显式画像推导掌握度/兴趣/差距（推荐与画像卡共用）。"""
    now = now or datetime.now(timezone.utc)
    views = _views(items, state_map)
    prof = _normalize_profile(profile)
    radar_rows = _radar_rows(items, views, radar)
    share = {r["skill"]: r["share"] for r in radar_rows}
    max_share = max(share.values(), default=0.0) or 1.0

    evidence: dict[str, list[float]] = {}
    interest: dict[str, float] = {}
    fav_counts: dict[str, int] = {}
    completed_by_skill: dict[str, list[dict]] = {}
    skipped: list[dict] = []
    counts = {"favorites": 0, "read": 0, "completed": 0, "skipped": 0}
    has_state = False

    for skill in prof["my_skills"]:
        evidence.setdefault(skill, []).append(EXPLICIT_SKILL_EVIDENCE)
    for skill in ROLE_SKILLS.get(prof["role"], []):
        interest[skill] = interest.get(skill, 0.0) + 0.35

    for view in views:
        state = view["state"]
        skills = list(dict.fromkeys(view["skills"] or []))
        keys = list(dict.fromkeys(skills + list(view["tags"] or [])))
        mult = DIFFICULTY_MULTIPLIER[view["difficulty_idx"]]
        if state["completed"]:
            has_state = True
            counts["completed"] += 1
            base = COMPLETED_EVIDENCE.get(view["item_type"], COMPLETED_EVIDENCE["default"])
            review = state.get("review") or {}
            if review.get("last_result") == "remembered":
                # 记得 = 证据刷新：衰减从最近一次复习算起。
                factor = _decay(review.get("last_at") or state["completed_at"]
                                or state["updated_at"], now)
            elif review.get("last_result") == "forgot":
                # 忘了 = 证据打折：学过但没记住，掌握度证据乘 0.55。
                factor = _decay(review.get("last_at") or state["completed_at"]
                                or state["updated_at"], now) * 0.55
            else:
                factor = _decay(state["completed_at"] or state["updated_at"], now)
            for skill in skills:
                evidence.setdefault(skill, []).append(_clamp(base * mult * factor, 0, 0.95))
                completed_by_skill.setdefault(skill, []).append(view)
            for key in keys:
                interest[key] = interest.get(key, 0.0) + 0.5
        elif state["read"]:
            has_state = True
            counts["read"] += 1
            factor = _decay(state["read_at"] or state["updated_at"], now)
            for skill in skills:
                evidence.setdefault(skill, []).append(_clamp(READ_EVIDENCE * mult * factor, 0, 0.95))
            for key in keys:
                interest[key] = interest.get(key, 0.0) + 0.35
        if state["favorite"]:
            has_state = True
            counts["favorites"] += 1
            for skill in skills:
                fav_counts[skill] = fav_counts.get(skill, 0) + 1
            for key in keys:
                interest[key] = interest.get(key, 0.0) + 1.0
        if state["skipped"]:
            has_state = True
            counts["skipped"] += 1
            skipped.append(view)
            for key in keys:
                interest[key] = interest.get(key, 0.0) - 1.0
        if state["feedback"]:
            has_state = True
            for key in keys:
                interest[key] = interest.get(key, 0.0) + 1.2 * state["feedback"]

    evidence_mastery: dict[str, float] = {}
    for skill, values in evidence.items():
        remain = 1.0
        for value in values:
            remain *= (1.0 - _clamp(value, 0, 0.95))
        evidence_mastery[skill] = _round4(min(0.98, 1.0 - remain))
    mastery: dict[str, float] = {}
    calibration: dict[str, dict] = {}
    calibrated_skills = set(evidence_mastery) | set(prof["self_ratings"]) \
        | {r["skill"] for r in radar_rows}
    for skill in calibrated_skills:
        ev = evidence_mastery.get(skill, 0.0)
        rating = prof["self_ratings"].get(skill, "")
        value, provenance = calibrate_mastery(ev, rating)
        mastery[skill] = value
        calibration[skill] = {
            "skill": skill, "self_rating": rating,
            "evidence_mastery": ev, "evidence_band": BAND_LABELS[band_of(ev)],
            "mastery": value, "band": BAND_LABELS[band_of(value)],
            "provenance": provenance,
        }
    bands = {skill: band_of(value) for skill, value in mastery.items()}
    gaps = []
    for row in radar_rows:
        skill = row["skill"]
        if mastery.get(skill, 0.0) < BAND_THRESHOLDS[2]:
            gaps.append({**row, "mastery": mastery.get(skill, 0.0),
                         "band": BAND_LABELS[band_of(mastery.get(skill, 0.0))]})
    cold_start = not has_state and not prof["role"] and not prof["my_skills"] \
        and not prof["target_certs"] and not prof["self_ratings"]
    return {
        "profile": prof, "mastery": mastery, "evidence_mastery": evidence_mastery,
        "calibration": calibration, "bands": bands,
        "interest": {k: _round4(v) for k, v in interest.items()},
        "fav_counts": fav_counts, "completed_by_skill": completed_by_skill,
        "skipped": skipped, "counts": counts, "radar": radar_rows,
        "share": share, "max_share": max_share, "gaps": gaps,
        "cold_start": cold_start, "views": views, "now": now,
    }


def profile_summary(built: dict, top_n: int = 12) -> dict:
    """画像卡/接口用的可序列化摘要：掌握度条、差距、状态计数。"""
    mastery = built["mastery"]
    skills = []
    ordered = sorted(set(list(mastery) + [r["skill"] for r in built["radar"]]),
                     key=lambda s: (-mastery.get(s, 0.0), -built["share"].get(s, 0.0), s))
    for skill in ordered[:max(1, int(top_n))]:
        value = mastery.get(skill, 0.0)
        band = band_of(value)
        calib = (built.get("calibration") or {}).get(skill, {})
        skills.append({"skill": skill, "mastery": value, "band": BAND_LABELS[band],
                       "band_idx": band, "share": built["share"].get(skill, 0.0),
                       "gap": value < BAND_THRESHOLDS[2] and skill in built["share"],
                       "self_rating": calib.get("self_rating", ""),
                       "evidence_mastery": calib.get("evidence_mastery", value),
                       "evidence_band": calib.get("evidence_band", BAND_LABELS[band]),
                       "provenance": calib.get("provenance", f"行为证据{BAND_LABELS[band]}")})
    return {"profile": built["profile"], "skills": skills,
            "gaps": built["gaps"][:5], "counts": built["counts"],
            "cold_start": built["cold_start"]}


def _freshness(view: dict, now: datetime) -> float:
    dt = _parse_dt(view.get("published_at"))
    if dt is None:
        return 0.5 if view["item_type"] in ("course", "cert") else 0.3
    days = max(0.0, (now - dt).total_seconds() / 86400)
    return _round4(math.exp(-days / _HALF_LIFE_DAYS.get(view["item_type"], 14.0)))


def _popularity(view: dict) -> float:
    if view.get("score"):
        return _round4(_clamp(view["score"] / 1.3))
    return _round4(min(1.0, math.log10(max(0.0, view.get("heat", 0.0)) + 1) / 4))


def _cert_entries(views: list[dict], certs=None) -> list[dict]:
    entries = []
    if certs:
        for cert in certs:
            entries.append({
                "code": str(cert.get("code") or ""),
                "title": str(cert.get("title") or cert.get("name") or ""),
                "skills": list(cert.get("skills") or []),
                "prep_courses": list(cert.get("prep_courses") or []),
            })
        return entries
    for view in views:
        if view["item_type"] != "cert":
            continue
        extra = view.get("extra") or {}
        entries.append({
            "code": str(extra.get("code") or ""),
            "title": view["title"], "skills": list(extra.get("cert_skills") or view["skills"]),
            "prep_courses": list(extra.get("prep_courses") or []),
        })
    return entries


def _path_ids(views: list[dict], path) -> list[str]:
    if path:
        ids = []
        for step in path:
            if isinstance(step, dict):
                if step.get("id"):
                    ids.append(str(step["id"]))
            elif step:
                ids.append(str(step))
        return ids
    pool = [v for v in views if v["item_type"] in LEARNABLE_TYPES
            and (v.get("extra") or {}).get("liveness_status") != "dead"]
    pool.sort(key=lambda v: (v["difficulty_idx"], -v.get("score", 0.0),
                             v["title"], v["id"]))
    return [v["id"] for v in pool]


def _score_candidate(view: dict, built: dict, path_pos: dict[str, int],
                     cert_entries: list[dict]) -> dict:
    mastery = built["mastery"]
    skills = list(dict.fromkeys(view["skills"] or []))
    # 差距契合：市场占比（归一）× 未掌握程度，取最强技能
    gap_fit, gap_skill = 0.0, ""
    for skill in skills:
        value = (built["share"].get(skill, 0.0) / built["max_share"]) \
            * (1.0 - mastery.get(skill, 0.0))
        if value > gap_fit:
            gap_fit, gap_skill = value, skill
    # 下一步难度契合
    if skills:
        next_values = []
        for skill in skills:
            desired = DESIRED_DIFFICULTY[band_of(mastery.get(skill, 0.0))]
            next_values.append(NEXT_STEP_TABLE[view["difficulty_idx"] - desired])
        next_fit = sum(next_values) / len(next_values)
    else:
        next_fit = 0.35
    # 兴趣契合
    keys = list(dict.fromkeys(skills + list(view["tags"] or [])))
    if keys:
        pos = sum(_clamp(built["interest"].get(k, 0.0) / 2) for k in keys) / len(keys)
        neg = sum(_clamp(-built["interest"].get(k, 0.0) / 2) for k in keys) / len(keys)
        interest_fit = _clamp(0.25 + 0.75 * pos - 0.5 * neg)
    else:
        interest_fit = 0.25
    # 路径契合
    pos_in_path = path_pos.get(view["id"])
    if pos_in_path is None:
        path_fit = 0.0
    elif pos_in_path < 5:
        path_fit = (1.0, 0.85, 0.7, 0.55, 0.4)[pos_in_path]
    else:
        path_fit = 0.18
    # 证书契合
    cert_fit, cert_code, cert_prep = 0.0, "", False
    targets = {t.lower() for t in built["profile"]["target_certs"]}
    view_url = normalize_url(view["url"])
    for cert in cert_entries:
        if not targets or (cert["code"].lower() not in targets
                           and cert["title"].lower() not in targets):
            continue
        prep_hit = any(normalize_url(str(p.get("url") or "")) == view_url
                       or str(p.get("title") or "") == view["title"]
                       for p in cert["prep_courses"])
        if prep_hit:
            cert_fit, cert_code, cert_prep = 1.0, cert["code"], True
            break
        if targets and set(skills) & set(cert["skills"]):
            cert_fit, cert_code = max(cert_fit, 0.35), cert["code"]
    freshness = _freshness(view, built["now"])
    popularity = _popularity(view)
    components = {"gap": _round4(gap_fit), "next_step": _round4(next_fit),
                  "interest": _round4(interest_fit), "path": _round4(path_fit),
                  "cert": _round4(cert_fit), "freshness": freshness,
                  "popularity": popularity}
    raw = sum(WEIGHTS[k] * components[k] for k in WEIGHTS)
    penalties: dict[str, float] = {}
    # 跳过相似惩罚
    skip_pen = 0.0
    for skipped in built["skipped"]:
        shared = set(skills) & set(skipped["skills"] or [])
        same_source = view["source"] == skipped["source"] or \
            view["platform"] == skipped["platform"]
        if shared and same_source:
            skip_pen = max(skip_pen, PENALTIES["skip_similar"])
        elif shared:
            skip_pen = max(skip_pen, 0.06)
        elif same_source:
            skip_pen = max(skip_pen, 0.05)
    if skip_pen:
        penalties["skip_similar"] = _round4(skip_pen)
    if skills and view["difficulty_idx"] == 0 and \
            all(mastery.get(s, 0.0) >= BAND_THRESHOLDS[2] for s in skills):
        penalties["too_easy"] = PENALTIES["too_easy"]
    if skills and any(band_of(mastery.get(s, 0.0)) == 0 for s in skills):
        if view["difficulty_idx"] == 2:
            penalties["too_hard"] = PENALTIES["too_hard"]
        elif view["difficulty_idx"] == 1 and not built["cold_start"]:
            penalties["too_hard"] = 0.05
    raw -= sum(penalties.values())
    # 理由：按分量贡献排序
    reasons: list[tuple[float, str]] = []
    if built["cold_start"]:
        reasons.append((9.0, "冷启动推荐：先按市场热度与岗位需求排序"))
    if gap_skill and components["gap"] >= 0.2:
        pct = round(built["share"].get(gap_skill, 0.0) * 100)
        reasons.append((WEIGHTS["gap"] * components["gap"],
                        f"补你的 {gap_skill} 差距（市场 {pct}%）"))
    completed_rel = None
    for skill in skills:
        for done in built["completed_by_skill"].get(skill, []):
            if view["difficulty_idx"] == min(2, done["difficulty_idx"] + 1):
                completed_rel = (skill, done)
                break
        if completed_rel:
            break
    if completed_rel:
        reasons.append((WEIGHTS["next_step"] * components["next_step"] + 0.05,
                        f"你学完「{completed_rel[1]['title']}」后的下一步"))
    elif components["next_step"] >= 0.8 and skills:
        skill = skills[0]
        reasons.append((WEIGHTS["next_step"] * components["next_step"],
                        f"难度正好：你的 {skill} 在{BAND_LABELS[band_of(mastery.get(skill, 0.0))]}阶段，这条是{view['difficulty']}"))
    fav_skill = max(skills, key=lambda s: built["fav_counts"].get(s, 0), default="")
    if fav_skill and built["fav_counts"].get(fav_skill, 0) >= 2:
        reasons.append((WEIGHTS["interest"] * components["interest"] + 0.02,
                        f"你收藏过 {built['fav_counts'][fav_skill]} 条 {fav_skill} 内容"))
    elif components["interest"] >= 0.5 and skills:
        reasons.append((WEIGHTS["interest"] * components["interest"],
                        f"和你关注的 {skills[0]} 方向一致"))
    if cert_prep:
        reasons.append((WEIGHTS["cert"] * components["cert"],
                        f"{cert_code} 备考映射课程"))
    elif cert_code and components["cert"] > 0:
        reasons.append((WEIGHTS["cert"] * components["cert"],
                        f"与目标证书 {cert_code} 的技能相关"))
    if pos_in_path is not None and pos_in_path < 5:
        reasons.append((WEIGHTS["path"] * components["path"],
                        f"在你的学习路径下一步（第 {pos_in_path + 1} 步）"))
    if components["freshness"] >= 0.75:
        reasons.append((WEIGHTS["freshness"] * components["freshness"],
                        "近期更新，适合今天看"))
    elif components["popularity"] >= 0.7:
        reasons.append((WEIGHTS["popularity"] * components["popularity"],
                        "热度高，适合优先看"))
    reasons.sort(key=lambda pair: -pair[0])
    reason_texts = [text for _, text in reasons[:3]]
    if not reason_texts:
        reason_texts = ["综合评分靠前，值得今天看一条"]
    if penalties.get("skip_similar"):
        reason_texts.append("与你跳过的内容相似，已降权")
    return {"raw": _round4(raw), "components": components, "penalties": penalties,
            "reasons": reason_texts, "gap_skill": gap_skill}


def exclusion_ids(items, rules=None, include_archived: bool = False,
                  now: datetime | None = None) -> tuple[set[str], dict]:
    """v1.6 排除集：规则隐藏 + 归档（>180 天非目录条目）。

    返回 (排除 id 集, {hidden_count, archived_count, pinned_ids})。
    掌握度证据仍用全部条目（build_profile 不受影响），只排除候选。
    """
    from .quality import is_archived
    hidden_ids: set[str] = set()
    pinned_ids: list[str] = []
    if rules:
        from ..rules import apply_rules
        result = apply_rules(items, rules)
        hidden_ids = set(result["hidden_ids"])
        pinned_ids = result["pinned_ids"]
    archived_ids: set[str] = set()
    if not include_archived:
        for item in items or []:
            if is_archived(item, now):
                archived_ids.add(str(item.get("id") if isinstance(item, dict)
                                     else getattr(item, "id", "")))
    info = {"hidden_count": len(hidden_ids), "archived_count": len(archived_ids),
            "pinned_ids": pinned_ids}
    return hidden_ids | archived_ids, info


def recommend_items(items, state_map: dict | None = None, profile: dict | None = None,
                    radar=None, path=None, certs=None, top_n: int = 6,
                    now: datetime | None = None, built: dict | None = None,
                    exclude_ids: set[str] | None = None) -> list[dict]:
    """个性化推荐 Top N：排除已读/学完/不感兴趣与死链，贪心多样性重排。"""
    built = built or build_profile(items, state_map, profile, radar, now)
    exclude_ids = exclude_ids or set()
    views = built["views"]
    cert_entries = _cert_entries(views, certs)
    path_ids = _path_ids(views, path)
    by_id = {v["id"]: v for v in views}
    remaining_path = [pid for pid in path_ids
                      if pid in by_id
                      and not by_id[pid]["state"]["completed"]
                      and not by_id[pid]["state"]["read"]
                      and not by_id[pid]["state"]["skipped"]]
    path_pos = {pid: i for i, pid in enumerate(remaining_path)}
    candidates = []
    for view in views:
        state = view["state"]
        if view["id"] in exclude_ids:
            continue
        if view["item_type"] not in LEARNABLE_TYPES:
            continue
        if state["read"] or state["completed"] or state["skipped"]:
            continue
        if (view.get("extra") or {}).get("liveness_status") == "dead":
            continue
        scored = _score_candidate(view, built, path_pos, cert_entries)
        candidates.append((view, scored))
    candidates.sort(key=lambda pair: (-pair[1]["raw"], -pair[0].get("score", 0.0),
                                      pair[0]["title"], pair[0]["id"]))
    selected: list[dict] = []
    pool = list(candidates)
    total_weight = sum(WEIGHTS.values())
    while pool and len(selected) < max(0, int(top_n)):
        best_idx, best_adjusted, best_pen = 0, None, 0.0
        for idx, (view, scored) in enumerate(pool):
            same_source = sum(1 for s in selected if s["source"] == view["source"])
            same_platform = sum(1 for s in selected if s["platform"] == view["platform"])
            pen = min(PENALTIES["diversity"], 0.06 * same_source + 0.04 * same_platform)
            adjusted = scored["raw"] - pen
            if best_adjusted is None or adjusted > best_adjusted:
                best_idx, best_adjusted, best_pen = idx, adjusted, pen
        view, scored = pool.pop(best_idx)
        penalties = dict(scored["penalties"])
        if best_pen:
            penalties["diversity"] = _round4(best_pen)
        selected.append({
            "id": view["id"], "title": view["title"], "url": view["url"],
            "source": view["source"], "platform": view["platform"],
            "item_type": view["item_type"], "difficulty": view["difficulty"],
            "skills": view["skills"], "tags": view["tags"],
            "published_at": view["published_at"],
            "score": _round4(_clamp(best_adjusted / total_weight)),
            "raw_score": scored["raw"], "components": scored["components"],
            "penalties": penalties, "reasons": scored["reasons"],
            "state": view["state"],
        })
    return selected


def continue_learning(items, state_map: dict | None = None, profile: dict | None = None,
                      path=None, top_n: int = 5, built: dict | None = None,
                      exclude_ids: set[str] | None = None) -> list[dict]:
    """继续学习：路径下一步 + 收藏未读，按路径顺序优先。"""
    built = built or build_profile(items, state_map, profile)
    exclude_ids = exclude_ids or set()
    views = built["views"]
    by_id = {v["id"]: v for v in views}
    out: list[dict] = []
    seen: set[str] = set()
    for step, pid in enumerate(_path_ids(views, path), 1):
        view = by_id.get(pid)
        if not view or pid in exclude_ids or view["state"]["completed"] \
                or view["state"]["skipped"] or view["state"]["read"]:
            continue
        out.append({"id": view["id"], "title": view["title"], "url": view["url"],
                    "platform": view["platform"], "item_type": view["item_type"],
                    "difficulty": view["difficulty"], "skills": view["skills"],
                    "reason": f"学习路径第 {step} 步", "state": view["state"]})
        seen.add(pid)
        if len(out) >= max(0, int(top_n)):
            return out
    favs = [v for v in views if v["state"]["favorite"] and not v["state"]["read"]
            and not v["state"]["completed"] and not v["state"]["skipped"]
            and v["id"] not in seen and v["id"] not in exclude_ids]
    favs.sort(key=lambda v: (v["state"].get("favorite_at") or "", v.get("score", 0.0)),
              reverse=True)
    for view in favs:
        out.append({"id": view["id"], "title": view["title"], "url": view["url"],
                    "platform": view["platform"], "item_type": view["item_type"],
                    "difficulty": view["difficulty"], "skills": view["skills"],
                    "reason": "你收藏了还没看", "state": view["state"]})
        if len(out) >= max(0, int(top_n)):
            break
    return out


def review_queue(items, state_map: dict | None = None,
                 now: datetime | None = None, built: dict | None = None,
                 due_only: bool = True, limit: int = 50) -> list[dict]:
    """SRS 复习队列：学完条目按 1/3/7/14/30 天阶梯到期。"""
    now = now or datetime.now(timezone.utc)
    built = built or build_profile(items, state_map, now=now)
    out = []
    for view in built["views"]:
        schedule = review_schedule(view["state"], now)
        if not schedule:
            continue
        if due_only and not schedule["due"]:
            continue
        completed = _parse_dt(view["state"].get("completed_at"))
        age_days = (now - completed).days if completed else schedule["overdue_days"]
        out.append({
            "id": view["id"], "title": view["title"], "url": view["url"],
            "platform": view["platform"], "item_type": view["item_type"],
            "skills": view["skills"], "kind": "srs_due",
            "due_at": schedule["due_at"], "due": schedule["due"],
            "interval_idx": schedule["interval_idx"],
            "interval_days": schedule["interval_days"],
            "review_count": schedule["count"], "lapses": schedule["lapses"],
            "last_result": schedule["last_result"],
            "overdue_days": schedule["overdue_days"], "age_days": age_days,
            "reason": (f"今日复习：学完 {age_days} 天后到期"
                       if schedule["due"] else f"下次复习 {schedule['due_at'][:10]}"),
            "state": view["state"],
        })
    out.sort(key=lambda r: (r["due_at"], r["title"], r["id"]))
    return out[:max(0, int(limit))]


def review_reminders(items, state_map: dict | None = None,
                     favorite_days: int = 7, completed_days: int = 14,
                     now: datetime | None = None, built: dict | None = None) -> list[dict]:
    """复习提醒：SRS 到期优先；收藏超期与旧完成记录保留兼容提醒。"""
    now = now or datetime.now(timezone.utc)
    built = built or build_profile(items, state_map, now=now)
    out = []
    due_ids = set()
    for entry in review_queue(items, built=built, now=now):
        due_ids.add(entry["id"])
        out.append({**entry, "kind": "srs_due"})
    for view in built["views"]:
        state = view["state"]
        if state["favorite"] and not state["read"] and not state["completed"] \
                and not state["skipped"]:
            at = _parse_dt(state["favorite_at"] or state["updated_at"])
            if at and (now - at).days > int(favorite_days):
                out.append({"id": view["id"], "title": view["title"], "url": view["url"],
                            "kind": "favorite_stale", "age_days": (now - at).days,
                            "reason": f"收藏 {(now - at).days} 天了还没看"})
        if state["completed"] and view["id"] not in due_ids:
            at = _parse_dt(state["completed_at"] or state["updated_at"])
            if at and (now - at).days > int(completed_days):
                out.append({"id": view["id"], "title": view["title"], "url": view["url"],
                            "kind": "completed_review", "age_days": (now - at).days,
                            "reason": f"学完 {(now - at).days} 天了，值得回顾一次"})
    out.sort(key=lambda r: (0 if r.get("kind") == "srs_due" else 1,
                            r.get("due_at", ""), -r.get("age_days", 0)))
    return out


def cert_progress(items, state_map: dict | None = None, profile: dict | None = None,
                  certs=None, built: dict | None = None) -> list[dict]:
    """证书备考进度：目标证书（未设目标时全部）的备考课程完成数。"""
    built = built or build_profile(items, state_map, profile)
    views = built["views"]
    by_url = {normalize_url(v["url"]): v for v in views}
    by_title = {v["title"]: v for v in views}
    targets = {t.lower() for t in built["profile"]["target_certs"]}
    out = []
    for cert in _cert_entries(views, certs):
        if targets and cert["code"].lower() not in targets \
                and cert["title"].lower() not in targets:
            continue
        prep = cert["prep_courses"]
        if not prep:
            continue
        done, next_course = 0, None
        for course in prep:
            matched = by_url.get(normalize_url(str(course.get("url") or ""))) \
                or by_title.get(str(course.get("title") or ""))
            if matched and matched["state"]["completed"]:
                done += 1
            elif next_course is None:
                next_course = {"title": str(course.get("title") or ""),
                               "url": str(course.get("url") or ""),
                               "id": matched["id"] if matched else ""}
        out.append({"code": cert["code"], "title": cert["title"],
                    "done": done, "total": len(prep),
                    "label": f"{cert['code']} 备考进度 {done}/{len(prep)}",
                    "next": next_course})
    return out


def recommend_bundle(items, state_map: dict | None = None, profile: dict | None = None,
                     radar=None, path=None, certs=None, top_n: int = 6,
                     now: datetime | None = None, rules=None,
                     include_archived: bool = False) -> dict:
    """一次算齐推荐/继续学习/复习/证书进度/画像摘要（API 与简报共用）。

    v1.6：rules 命中的隐藏条目与归档条目从推荐/继续学习候选排除
    （掌握度证据与复习队列保留用户自己的学习记录）；排除计数随包返回。
    """
    built = build_profile(items, state_map, profile, radar, now)
    exclude, excl_info = exclusion_ids(items, rules=rules,
                                       include_archived=include_archived, now=now)
    queue = review_queue(items, built=built, now=now)
    try:
        from .cert_recommend import recommend_certs
        cert_recommendations = recommend_certs(items, built=built, certs=certs,
                                               radar=radar, now=now)
    except Exception:
        cert_recommendations = []
    return {
        "recommendations": recommend_items(items, built=built, path=path,
                                           certs=certs, top_n=top_n,
                                           exclude_ids=exclude),
        "continue_learning": continue_learning(items, built=built, path=path,
                                               exclude_ids=exclude),
        "hidden_count": excl_info["hidden_count"],
        "archived_count": excl_info["archived_count"],
        "pinned_ids": excl_info["pinned_ids"],
        "review_queue": queue,
        "review_reminders": review_reminders(items, built=built, now=now),
        "cert_progress": cert_progress(items, built=built, certs=certs),
        "cert_recommendations": cert_recommendations,
        "profile": profile_summary(built),
        "cold_start": built["cold_start"],
    }
