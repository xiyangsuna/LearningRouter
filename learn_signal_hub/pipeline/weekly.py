"""学习周报：由状态时间戳、雷达趋势与路线周计划生成，不补造历史。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..models import safe_float
from .recommend import _parse_dt, build_profile, review_queue

_TYPE_HOURS = {"course": 4.0, "video": 0.5, "paper": 1.0, "project": 6.0,
               "news": 0.5, "tool": 2.0, "cert": 0.0, "job": 0.0}


def _item_hours(view: dict, route_hours: dict[str, float]) -> float:
    if view["id"] in route_hours:
        return route_hours[view["id"]]
    minutes = safe_float((view.get("extra") or {}).get("duration_minutes"))
    if minutes:
        return round(minutes / 60, 2)
    return _TYPE_HOURS.get(view["item_type"], 1.0)


def build_weekly(items, state_map=None, profile=None, radar=None, route: dict | None = None,
                 health: list[dict] | None = None, now: datetime | None = None,
                 built: dict | None = None) -> dict:
    """生成周报 dict：本周学完、路线增量、雷达升降、新差距、复习到期、下周计划。"""
    now = now or datetime.now(timezone.utc)
    built = built or build_profile(items, state_map, profile, radar, now)
    views = built["views"]
    start = now - timedelta(days=7)
    route_steps = (route or {}).get("steps") or []
    route_hours = {str(s.get("id") or s.get("item_id") or ""): safe_float(s.get("est_hours"))
                   for s in route_steps}
    completed = []
    for view in views:
        at = _parse_dt(view["state"].get("completed_at"))
        if view["state"].get("completed") and at and start <= at <= now:
            completed.append({
                "id": view["id"], "title": view["title"], "url": view["url"],
                "item_type": view["item_type"], "skills": view["skills"],
                "completed_at": view["state"].get("completed_at", ""),
                "est_hours": _item_hours(view, route_hours),
            })
    completed.sort(key=lambda c: c["completed_at"], reverse=True)
    route_ids = {str(s.get("id") or s.get("item_id") or "") for s in route_steps}
    route_done_week = sum(1 for c in completed if c["id"] in route_ids)
    progress = (route or {}).get("progress") or {}
    total_steps = int(progress.get("total_steps") or len(route_steps) or 0)
    route_delta = round(route_done_week / total_steps, 4) if total_steps else 0.0
    radar_rows = radar or built.get("radar") or []
    movers_up, movers_down = [], []
    for row in radar_rows:
        delta = row.get("delta7")
        if not isinstance(delta, (int, float)):
            continue
        entry = {"skill": row.get("skill"), "delta7": delta,
                 "share": safe_float(row.get("share")),
                 "mentions": int(row.get("mentions") or 0)}
        (movers_up if delta > 0 else movers_down if delta < 0 else []).append(entry)
    movers_up.sort(key=lambda r: (-r["delta7"], r["skill"]))
    movers_down.sort(key=lambda r: (r["delta7"], r["skill"]))
    new_gaps = []
    for row in radar_rows:
        skill = row.get("skill")
        if skill and safe_float(row.get("share")) >= 0.15 \
                and built["mastery"].get(skill, 0.0) < 0.70 \
                and isinstance(row.get("delta7"), (int, float)) and row["delta7"] > 0:
            new_gaps.append({"skill": skill, "share": safe_float(row.get("share")),
                             "delta7": row["delta7"],
                             "mastery": built["mastery"].get(skill, 0.0)})
    new_gaps.sort(key=lambda r: (-r["share"], r["skill"]))
    queue = review_queue(items, built=built, now=now)
    weekly_plan = (route or {}).get("weekly_plan") or {}
    weeks = weekly_plan.get("weeks") or []
    next_week = weeks[0] if weeks else {}
    current = (route or {}).get("current_step") or {}
    if not next_week and current:
        next_week = {"week": 1, "titles": [current.get("title", "")],
                     "count": 1, "hours": safe_float(current.get("est_hours"))}
    alerts = []
    for row in health or []:
        streak = int(row.get("failure_streak_days") or 0)
        if streak >= 2:
            alerts.append(f"{row.get('source')} 已连续失败 {streak} 天")
    summary = (f"本周学完 {len(completed)} 条，路线推进 {route_done_week} 步"
               if completed else "本周暂无学完记录")
    if not completed and current.get("title"):
        summary += f"；下周先完成路线当前步：{current['title']}"
    return {
        "generated_at": now.isoformat(),
        "window": {"start": start.date().isoformat(), "end": now.date().isoformat()},
        "completed": completed,
        "completed_count": len(completed),
        "completed_hours": round(sum(c["est_hours"] for c in completed), 2),
        "route_progress": progress,
        "route_delta_steps": route_done_week,
        "route_delta": route_delta,
        "radar_movers_up": movers_up[:5],
        "radar_movers_down": movers_down[:5],
        "new_gap_skills": new_gaps[:5],
        "review_due_count": len(queue),
        "review_due": queue[:5],
        "next_week_plan": next_week,
        "projected_finish": weekly_plan.get("projected_finish", ""),
        "health_alerts": alerts,
        "summary": summary,
        "empty": not completed,
    }


def render_weekly_markdown(weekly: dict) -> str:
    lines = [f"## 本周学习周报（{weekly['window']['start']} 至 {weekly['window']['end']}）", ""]
    lines.append(f"- {weekly['summary']}；本周学完预计 {weekly['completed_hours']:g} 小时。")
    if weekly["completed"]:
        lines.append("- 本周学完：" + "；".join(c["title"] for c in weekly["completed"][:5]))
    if weekly["route_delta_steps"]:
        lines.append(f"- 路线本周推进 {weekly['route_delta_steps']} 步（{weekly['route_delta']:.0%}）。")
    if weekly["radar_movers_up"]:
        lines.append("- 雷达上升：" + "、".join(
            f"{r['skill']} +{r['delta7']}" for r in weekly["radar_movers_up"][:3]))
    if weekly["radar_movers_down"]:
        lines.append("- 雷达下降：" + "、".join(
            f"{r['skill']} {r['delta7']}" for r in weekly["radar_movers_down"][:3]))
    if weekly["new_gap_skills"]:
        lines.append("- 新差距技能：" + "、".join(r["skill"] for r in weekly["new_gap_skills"][:3]))
    lines.append(f"- 今日复习到期 {weekly['review_due_count']} 条。")
    plan = weekly.get("next_week_plan") or {}
    if plan.get("titles"):
        lines.append(f"- 下周计划：{plan.get('count', len(plan['titles']))} 步，"
                     f"预计 {safe_float(plan.get('hours')):g} 小时，先做「{plan['titles'][0]}」。")
    for alert in weekly.get("health_alerts") or []:
        lines.append(f"- 来源健康提醒：{alert}。")
    return "\n".join(lines)
