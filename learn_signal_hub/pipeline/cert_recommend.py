"""证书推荐：按岗位契合、差距覆盖、备考可行性与市场热度排序。

退役证书不直接推荐；若用户目标是退役证，推荐其替代证书并说明原因。
备考可行性用当前条目里的备考课存活状态，不拿种子存在冒充存活。
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..models import normalize_url, safe_float
from .recommend import BAND_THRESHOLDS, ROLE_SKILLS, _cert_entries, build_profile, item_view

_LEVEL_ORDER = {"入门": 0, "基础": 0, "中级": 1, "专业": 2, "高级": 2, "专家": 3}


def _cert_catalog(certs, views) -> list[dict]:
    if certs:
        out = []
        for cert in certs:
            out.append({
                "code": str(cert.get("code") or ""),
                "title": str(cert.get("title") or cert.get("name") or ""),
                "issuer": str(cert.get("issuer") or ""),
                "level": str(cert.get("level") or ""),
                "skills": list(cert.get("skills") or []),
                "status": str(cert.get("status") or "active"),
                "replaced_by": str(cert.get("replaced_by") or ""),
                "url": str(cert.get("url") or cert.get("official_url") or ""),
                "prep_courses": list(cert.get("prep_courses") or []),
            })
        return out
    out = []
    for view in views:
        if view["item_type"] != "cert":
            continue
        extra = view.get("extra") or {}
        out.append({
            "code": str(extra.get("code") or ""), "title": view["title"],
            "issuer": str(extra.get("issuer") or ""), "level": str(extra.get("level") or ""),
            "skills": list(extra.get("cert_skills") or view["skills"]),
            "status": str(extra.get("status") or "active"),
            "replaced_by": str(extra.get("replaced_by") or ""),
            "url": view["url"], "prep_courses": list(extra.get("prep_courses") or []),
        })
    return out


def _prep_stats(cert: dict, views: list[dict]) -> dict:
    by_url = {normalize_url(v["url"]): v for v in views}
    by_title = {v["title"]: v for v in views}
    prep = cert.get("prep_courses") or []
    alive = done = 0
    hours = 0.0
    for course in prep:
        matched = by_url.get(normalize_url(str(course.get("url") or ""))) \
            or by_title.get(str(course.get("title") or ""))
        status = ((matched or {}).get("extra") or {}).get("liveness_status") \
            or course.get("liveness_status") or "unknown"
        if status == "alive":
            alive += 1
        if matched and matched["state"]["completed"]:
            done += 1
        else:
            minutes = safe_float(((matched or {}).get("extra") or {}).get("duration_minutes")
                                 or course.get("duration_minutes"))
            hours += minutes / 60 if minutes else 4.0
    return {"total": len(prep), "alive": alive, "done": done,
            "est_hours": round(hours, 2)}


def recommend_certs(items, state_map=None, profile=None, radar=None, certs=None,
                    route: dict | None = None, top_n: int = 3,
                    now: datetime | None = None, built: dict | None = None) -> list[dict]:
    """返回 Top N 推荐证书：[{code,title,score,components,reasons,prep,...}]。"""
    built = built or build_profile(items, state_map, profile, radar, now)
    views = built["views"]
    catalog = _cert_catalog(certs, views)
    if not catalog:
        return []
    role = built["profile"].get("role") or ""
    role_skills = set(ROLE_SKILLS.get(role, []))
    mastery = built["mastery"]
    share = built["share"]
    max_share = built["max_share"] or 1.0
    targets = {t.lower() for t in built["profile"].get("target_certs") or []}
    by_code = {c["code"].lower(): c for c in catalog if c["code"]}
    route_hours: dict[str, float] = {}
    if route:
        for summary in route.get("cert_summaries") or []:
            route_hours[str(summary.get("code") or "")] = safe_float(summary.get("est_hours"))
    scored = []
    for cert in catalog:
        replaced_from = ""
        if cert["status"] == "retired":
            continue
        for old in catalog:
            if old["status"] == "retired" and old["code"].lower() in targets \
                    and cert["code"] and cert["code"] in str(old.get("replaced_by") or ""):
                replaced_from = old["code"]
        skills = [s for s in cert["skills"] if s]
        if not skills:
            continue
        role_fit = (len(set(skills) & role_skills) / max(1, len(role_skills))) if role_skills else 0.25
        gap_skills = [s for s in skills if mastery.get(s, 0.0) < BAND_THRESHOLDS[2]]
        gap_coverage = sum(share.get(s, 0.0) / max_share for s in gap_skills) / max(1, len(skills))
        market_heat = sum(share.get(s, 0.0) for s in skills) / max(1, len(skills))
        prep = _prep_stats(cert, views)
        if cert["code"] in route_hours:
            prep["est_hours"] = route_hours[cert["code"]]
        prep_feasibility = (prep["alive"] / prep["total"]) if prep["total"] else 0.3
        if prep["total"] and prep["alive"] == 0:
            prep_feasibility = 0.05
        level = _LEVEL_ORDER.get(cert["level"], 1)
        mastered_ratio = sum(1 for s in skills if mastery.get(s, 0.0) >= BAND_THRESHOLDS[2]) / len(skills)
        level_fit = 0.8
        if level == 0 and mastered_ratio > 0.7:
            level_fit = 0.35
        elif level >= 2 and mastered_ratio < 0.25:
            level_fit = 0.45
        score = round(0.30 * role_fit + 0.30 * gap_coverage + 0.20 * prep_feasibility
                      + 0.12 * market_heat + 0.08 * level_fit
                      + (0.08 if replaced_from else 0), 4)
        reasons = []
        if role_skills and set(skills) & role_skills:
            reasons.append(f"与目标岗位 {role} 高度相关")
        if gap_skills:
            reasons.append("覆盖你的 " + "/".join(gap_skills[:3]) + " 差距")
        if prep["total"]:
            reasons.append(f"备考课 {prep['alive']}/{prep['total']} 存活，预计 {prep['est_hours']:g} 小时")
        if market_heat:
            reasons.append(f"覆盖技能市场占比平均 {market_heat:.0%}")
        if replaced_from:
            reasons.append(f"已退役 {replaced_from} 的替代证书")
        if cert["code"].lower() in targets:
            reasons.append("已在你的目标证书中")
        scored.append({
            "code": cert["code"], "title": cert["title"], "issuer": cert["issuer"],
            "level": cert["level"], "skills": skills, "url": cert["url"],
            "status": cert["status"], "score": score,
            "components": {"role_fit": round(role_fit, 4),
                           "gap_coverage": round(gap_coverage, 4),
                           "prep_feasibility": round(prep_feasibility, 4),
                           "market_heat": round(market_heat, 4),
                           "level_fit": round(level_fit, 4)},
            "prep": prep, "gap_skills": gap_skills,
            "replaced_from": replaced_from,
            "reasons": reasons[:4], "reason": reasons[0] if reasons else "综合契合度较高",
        })
    scored.sort(key=lambda c: (-c["score"], c["code"], c["title"]))
    return scored[:max(0, int(top_n))]
