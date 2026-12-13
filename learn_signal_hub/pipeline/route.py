"""完整个性化推荐路线：从你的当前学习状态走到目标岗位/证书。

路线不是简单按难度排的条目列表，而是分阶段、可自适应的学习计划：

  目标技能 = 岗位必需技能 ∪ 目标证书技能 ∪ 岗位雷达高频差距技能，
             再补齐全部前置技能（技能依赖图）。
  排序     = 前置关系优先（拓扑序），同层按市场热度（占比、Δ7）排序。
  阶段     = 基础补齐 → 核心技能 → 项目实战 → 证书备考 → 面试冲刺。
  每一步   = 存活课程（按你的档位+1 难度）→ 项目实战 → 深化材料，
             带预计学时、市场热度和中文理由。
  自适应   = 学完一步后掌握度上升，后续步骤按新档位重排；
             跳过一步自动换同技能同难度替代；雷达刷新带来的新技能标「新增」。
  周计划   = 按每周可投入小时数把剩余步骤排进第 1/2/3…周，给出预计完成日期。

算法为纯函数（与公网静态页 JS 实现对齐，parity 测试守卫）：
同一画像 + 同一条目集 → 同一路线。预计学时与依赖图是人工策展的估计，
不是测评结果，文档中明示。
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from ..models import normalize_url, safe_float
from ..skills import enriched_radar, region_of
from .recommend import (BAND_LABELS, BAND_THRESHOLDS, DESIRED_DIFFICULTY,
                        LEARNABLE_TYPES, ROLE_SKILLS, WEIGHTS,
                        _cert_entries as _recommend_cert_entries,
                        _score_candidate, band_of, build_profile)

# 路线技能集：技能词典中可学、可排路线的部分（Project/Paper/Course/Video
# 是条目类型不是技能，English/Math 不作为路线目标技能单独排步）。
ROUTE_SKILLS = ("AI", "LLM", "Agent", "MCP", "RAG", "Prompt", "Eval",
                "Python", "Java", "Frontend", "Backend", "Data", "DevOps",
                "Security", "FDE", "Mobile", "Math")
_ROUTE_SKILL_SET = set(ROUTE_SKILLS)

# 技能依赖图：技能 → 前置技能（人工策展；无环，测试守卫）。
# 例：Prompt → RAG → Eval；Python → Agent → MCP；Data → Backend → DevOps/Security。
SKILL_DEPS: dict[str, list[str]] = {
    "AI": [],
    "LLM": ["AI"],
    "Prompt": ["LLM"],
    "RAG": ["Prompt", "LLM", "Data", "Python"],
    "Agent": ["LLM", "Prompt", "Python"],
    "MCP": ["Agent", "Backend"],
    "Eval": ["RAG", "LLM"],
    "Python": [],
    "Java": [],
    "Frontend": [],
    "Backend": ["Data"],
    "Data": [],
    "DevOps": ["Backend"],
    "Security": ["Backend"],
    "FDE": ["Agent", "Backend", "Eval"],
    "Mobile": ["Frontend"],
    "Math": [],
}

STAGES = (
    ("foundation", "基础补齐"),
    ("core", "核心技能"),
    ("project", "项目实战"),
    ("cert", "证书备考"),
    ("interview", "面试冲刺"),
)
STAGE_LABELS = dict(STAGES)
STAGE_ORDER = {key: i for i, (key, _) in enumerate(STAGES)}

# 预计学时默认值（小时）：课程有真实时长时用真实时长，否则按类型估。
EST_HOURS_DEFAULTS = {"course": 4.0, "video": 0.5, "paper": 1.0,
                      "project": 6.0, "news": 0.5, "tool": 2.0,
                      "cert": 0.0, "job": 0.0}
GAP_THRESHOLD = 0.15          # 雷达占比达到该值且未熟练 → 进路线目标
SATISFIED_MASTERY = BAND_THRESHOLDS[2]  # 0.70 熟练：视为已达成，不再排步
DEFAULT_ROLE = "Agent 开发工程师"
DEFAULT_HOURS_PER_WEEK = 5.0
INTERVIEW_KEYWORDS = ("面试", "面经", "interview", "八股", "刷题", "校招", "社招",
                      "笔试", "算法题", "leetcode")
REVIEW_KEYWORDS = ("指南", "guide", "题库", "考点", "总结", "复盘", "checklist",
                   "roadmap", "路线图", "知识图谱")
_SLOT_ORDER = {"course": 0, "learn": 0, "deepening": 1, "project": 2,
               "cert_prep": 0, "interview": 0}
_TOTAL_WEIGHT = sum(WEIGHTS.values())


def route_defaults() -> dict:
    """站点 data.json 用的路线静态配置（公网页 JS 路线计算的输入）。"""
    return {
        "schema_version": 2,
        "role_skills": {k: list(v) for k, v in ROLE_SKILLS.items()},
        "skill_deps": {k: list(v) for k, v in SKILL_DEPS.items()},
        "route_skills": list(ROUTE_SKILLS),
        "stages": [{"key": k, "label": v} for k, v in STAGES],
        "variants": ["full", "fast"],
        "default_variant": "full",
        "default_hours_per_week": DEFAULT_HOURS_PER_WEEK,
        "gap_threshold": GAP_THRESHOLD,
        "est_hours_defaults": dict(EST_HOURS_DEFAULTS),
        "default_role": DEFAULT_ROLE,
    }


def validate_skill_graph(deps: dict | None = None) -> list[str]:
    """校验依赖图：引用技能都存在、无环。返回错误列表（空 = 合法）。"""
    graph = deps or SKILL_DEPS
    errors: list[str] = []
    for skill, prereqs in graph.items():
        if skill not in _ROUTE_SKILL_SET:
            errors.append(f"未知技能：{skill}")
        for pre in prereqs:
            if pre not in _ROUTE_SKILL_SET:
                errors.append(f"{skill} 的前置技能不存在：{pre}")
            if pre == skill:
                errors.append(f"{skill} 不能以自己为前置")
    color: dict[str, int] = {}

    def visit(node: str, stack: list[str]) -> None:
        color[node] = 1
        for pre in graph.get(node, []):
            if pre not in graph:
                continue
            if color.get(pre) == 1:
                errors.append("依赖环：" + " → ".join(stack + [node, pre]))
            elif color.get(pre, 0) == 0:
                visit(pre, stack + [node])
        color[node] = 2

    for node in graph:
        if color.get(node, 0) == 0:
            visit(node, [])
    return errors


def _round4(value: float) -> float:
    return round(float(value), 4)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _radar_map(items, views, radar, profile, now) -> dict[str, dict]:
    """技能 → {share, mentions, delta7, trend}。优先用传入雷达（保留 Δ7）。"""
    rows: list[dict] = []
    if radar:
        rows = [{"skill": str(r.get("skill")), "mentions": int(r.get("mentions") or 0),
                 "share": safe_float(r.get("share")),
                 "delta7": r.get("delta7"), "trend": list(r.get("trend") or []),
                 "domestic_mentions": int(r.get("domestic_mentions") or 0),
                 "domestic_share": safe_float(r.get("domestic_share")),
                 "overseas_mentions": int(r.get("overseas_mentions") or 0),
                 "overseas_share": safe_float(r.get("overseas_share"))}
                for r in radar if r.get("skill")]
    elif items and not isinstance(items[0], dict):
        rows = enriched_radar(items, my_skills=(profile or {}).get("my_skills"))
    else:
        jobs = [v for v in views if v["item_type"] == "job"]
        counts: dict[str, int] = {}
        region_counts: dict[str, dict[str, int]] = {"domestic": {}, "overseas": {}}
        region_totals = {"domestic": 0, "overseas": 0}
        end = now.date()
        window = [end - timedelta(days=13 - i) for i in range(14)]
        index = {d.isoformat(): i for i, d in enumerate(window)}
        series: dict[str, list[int]] = {}
        for view in jobs:
            region = region_of(view) or "overseas"
            region_totals[region] = region_totals.get(region, 0) + 1
            skills = set(view["job_skills"] or view["skills"])
            for skill in skills:
                counts[skill] = counts.get(skill, 0) + 1
                region_counts[region][skill] = region_counts[region].get(skill, 0) + 1
            day = str(view.get("published_at") or "")[:10]
            pos = index.get(day)
            if pos is not None:
                for skill in skills:
                    series.setdefault(skill, [0] * 14)[pos] += 1
        total = len(jobs)
        for skill, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            trend = series.get(skill, [])
            rows.append({"skill": skill, "mentions": n,
                         "share": round(n / total, 3) if total else 0.0,
                         "delta7": (sum(trend[7:]) - sum(trend[:7])) if trend else None,
                         "trend": trend,
                         "domestic_mentions": region_counts["domestic"].get(skill, 0),
                         "domestic_share": round(region_counts["domestic"].get(skill, 0)
                                                 / region_totals["domestic"], 3)
                         if region_totals["domestic"] else 0.0,
                         "overseas_mentions": region_counts["overseas"].get(skill, 0),
                         "overseas_share": round(region_counts["overseas"].get(skill, 0)
                                                 / region_totals["overseas"], 3)
                         if region_totals["overseas"] else 0.0})
    return {r["skill"]: r for r in rows}


def _cert_entries_route(views: list[dict], certs=None) -> list[dict]:
    """路线用证书条目：代码/技能/备考课/状态/替代（比推荐版多状态字段）。"""
    entries: list[dict] = []
    if certs:
        for cert in certs:
            entries.append({
                "code": str(cert.get("code") or ""),
                "title": str(cert.get("title") or cert.get("name") or ""),
                "skills": [s for s in (cert.get("skills") or []) if s in _ROUTE_SKILL_SET],
                "prep_courses": list(cert.get("prep_courses") or []),
                "status": str(cert.get("status") or "active"),
                "replaced_by": str(cert.get("replaced_by") or ""),
            })
        return entries
    for view in views:
        if view["item_type"] != "cert":
            continue
        extra = view.get("extra") or {}
        entries.append({
            "code": str(extra.get("code") or ""),
            "title": view["title"],
            "skills": [s for s in (extra.get("cert_skills") or view["skills"])
                       if s in _ROUTE_SKILL_SET],
            "prep_courses": list(extra.get("prep_courses") or []),
            "status": str(extra.get("status") or "active"),
            "replaced_by": str(extra.get("replaced_by") or ""),
        })
    return entries


def _resolve_target_certs(entries: list[dict], targets: list[str]) -> tuple[list[dict], list[str]]:
    """目标证书解析：退役证书自动换到替代证书（并在 notes 里说明）。"""
    by_code = {e["code"].lower(): e for e in entries if e["code"]}
    by_title = {e["title"].lower(): e for e in entries if e["title"]}
    resolved: list[dict] = []
    notes: list[str] = []
    seen: set[str] = set()
    for target in targets or []:
        entry = by_code.get(str(target).lower()) or by_title.get(str(target).lower())
        if entry is None:
            notes.append(f"目标证书 {target} 不在证书目录中，路线未纳入其备考步骤")
            continue
        if entry["status"] == "retired" and entry["replaced_by"]:
            replacement = by_code.get(entry["replaced_by"].lower())
            if replacement is not None:
                notes.append(f"{entry['code']} 已退役，路线改按替代证书 {replacement['code']} 备考")
                entry = {**replacement, "replaced_from": entry["code"]}
            else:
                notes.append(f"{entry['code']} 已退役（替代：{entry['replaced_by']}），"
                             "目录中暂无替代证书条目")
        key = entry["code"].lower() or entry["title"].lower()
        if key not in seen:
            seen.add(key)
            resolved.append(entry)
    return resolved, notes


def _closure(skills: set[str]) -> set[str]:
    out = set(skills)
    stack = list(skills)
    while stack:
        skill = stack.pop()
        for pre in SKILL_DEPS.get(skill, []):
            if pre not in out:
                out.add(pre)
                stack.append(pre)
    return out


def _dependents_map(desired: set[str]) -> dict[str, list[str]]:
    """技能 → 依赖它的目标技能（直接依赖），供「前置技能」理由。"""
    deps: dict[str, list[str]] = {}
    for skill in desired:
        for pre in SKILL_DEPS.get(skill, []):
            if pre in desired:
                deps.setdefault(pre, []).append(skill)
    return {k: sorted(v) for k, v in deps.items()}


def _topo_order(active: set[str], satisfied: set[str],
                radar_map: dict[str, dict]) -> list[str]:
    """拓扑排序：前置先行；同层按市场热度（占比→Δ7→技能名）排序。"""
    def sort_key(skill: str):
        row = radar_map.get(skill, {})
        delta = row.get("delta7")
        return (-safe_float(row.get("share")),
                -(delta if isinstance(delta, (int, float)) else 0), skill)

    ordered: list[str] = []
    done = set(satisfied)
    remaining = set(active)
    while remaining:
        available = [s for s in remaining
                     if all(p in done or p not in active for p in SKILL_DEPS.get(s, []))]
        if not available:
            available = list(remaining)
        pick = sorted(available, key=sort_key)[0]
        ordered.append(pick)
        done.add(pick)
        remaining.discard(pick)
    return ordered


def _est_hours(view: dict) -> float:
    extra = view.get("extra") or {}
    minutes = safe_float(extra.get("duration_minutes"))
    if minutes > 0:
        return round(max(0.1, minutes / 60), 2)
    hours = safe_float(extra.get("duration_hours"))
    if hours > 0:
        return round(hours, 2)
    return EST_HOURS_DEFAULTS.get(view["item_type"], 1.0)


def _liveness(view: dict) -> str:
    extra = view.get("extra") or {}
    status = str(extra.get("liveness_status") or "")
    if not status and isinstance(extra.get("liveness"), dict):
        status = str(extra["liveness"].get("status") or "")
    return status


def _course_primary(view: dict) -> str:
    from ..collectors.courses import primary_skill_of
    return primary_skill_of(view)


def _market_heat(skill: str, radar_map: dict[str, dict]) -> dict:
    row = radar_map.get(skill, {})
    return {"share": safe_float(row.get("share")),
            "mentions": int(row.get("mentions") or 0),
            "delta7": row.get("delta7"),
            "domestic_share": safe_float(row.get("domestic_share")),
            "domestic_mentions": int(row.get("domestic_mentions") or 0),
            "overseas_share": safe_float(row.get("overseas_share")),
            "overseas_mentions": int(row.get("overseas_mentions") or 0)}


def _heat_text(heat: dict) -> str:
    pct = round(heat["share"] * 100)
    delta = heat.get("delta7")
    text = f"市场 {pct}% {'↑' if delta > 0 else '↓'}{abs(int(delta))}" \
        if isinstance(delta, (int, float)) and delta else f"市场 {pct}%"
    if heat.get("domestic_mentions"):
        text += f"（国内 {round(heat['domestic_share'] * 100)}%）"
    return text


def _make_step(view: dict, skill: str, kind: str, stage: str, built: dict,
               radar_map: dict, scored: dict | None, *, cert_codes=None,
               dependents=None, is_new: bool = False,
               extra_reasons=None) -> dict:
    mastery = built["mastery"].get(skill, 0.0)
    band = band_of(mastery)
    heat = _market_heat(skill, radar_map)
    reasons: list[str] = []
    if is_new:
        reasons.append(f"新增：市场新信号把 {skill} 带进路线")
    if kind == "cert_prep" and cert_codes:
        reasons.append(f"{cert_codes[0]} 备考映射课程")
    if kind == "project":
        reasons.append(f"项目实战：把 {skill} 用到可展示的项目里")
    if kind == "interview":
        reasons.append(f"面试冲刺：复盘 {skill} 高热考点")
    for dep in (dependents or {}).get(skill, [])[:1]:
        reasons.append(f"前置技能：为 {dep} 打基础")
    if heat["share"] >= GAP_THRESHOLD and mastery < SATISFIED_MASTERY:
        reasons.append(f"补你的 {skill} 差距（市场 {round(heat['share'] * 100)}%）")
    if cert_codes and kind != "cert_prep":
        reasons.append(f"与目标证书 {cert_codes[0]} 的技能相关")
    if view["difficulty_idx"] == DESIRED_DIFFICULTY[band]:
        reasons.append(f"难度正好：你的 {skill} 在{BAND_LABELS[band]}阶段，这条是{view['difficulty']}")
    if heat["share"] >= GAP_THRESHOLD:
        reasons.append(f"市场热度 {_heat_text(heat)}")
    for text in (extra_reasons or []):
        if text not in reasons:
            reasons.append(text)
    if view["state"]["completed"]:
        reasons.append("已学完，计入路线进度")
    if not reasons:
        reasons.append(f"路线步骤：补齐 {skill}")
    raw = (scored or {}).get("raw", 0.0)
    return {
        "id": view["id"], "item_id": view["id"],
        "title": view["title"], "url": view["url"],
        "source": view["source"], "platform": view["platform"],
        "item_type": view["item_type"],
        "skill": skill, "skills": list(view["skills"] or []),
        "primary_skill": _course_primary(view) if view["item_type"] == "course" else "",
        "difficulty": view["difficulty"], "difficulty_idx": view["difficulty_idx"],
        "kind": kind, "stage": stage,
        "est_hours": _est_hours(view),
        "status": "completed" if view["state"]["completed"] else "pending",
        "completed": bool(view["state"]["completed"]),
        "read": bool(view["state"]["read"]),
        "score": _round4(_clamp(raw / _TOTAL_WEIGHT)) if scored else 0.0,
        "raw_score": raw,
        "components": (scored or {}).get("components", {}),
        "reasons": reasons[:4], "reason": reasons[0],
        "market_heat": heat, "cert_codes": list(cert_codes or []),
        "is_new": bool(is_new), "external": False,
        "week": None, "is_current": False,
    }


_SKILL_TITLE_ALIASES = {
    "AI": ("ai", "人工智能", "generative ai"),
    "LLM": ("llm", "大模型", "language model", "大语言模型"),
    "Agent": ("agent", "智能体"),
    "MCP": ("mcp", "model context"),
    "RAG": ("rag", "retrieval", "检索增强"),
    "Prompt": ("prompt", "提示"),
    "Eval": ("eval", "评测", "evaluation"),
    "Python": ("python",),
    "Java": ("java", "spring"),
    "Frontend": ("frontend", "前端", "react", "vue", "typescript"),
    "Backend": ("backend", "后端", "api", "fastapi"),
    "Data": ("data", "数据", "sql", "database"),
    "DevOps": ("devops", "kubernetes", "docker", "k8s"),
    "Security": ("security", "安全"),
    "FDE": ("fde", "forward deployed"),
    "Mobile": ("mobile", "android", "ios", "移动"),
    "Math": ("math", "数学"),
}


def _alias_hit(title: str, skill: str) -> bool:
    import re
    for alias in _SKILL_TITLE_ALIASES.get(skill, (skill.lower(),)):
        if alias.isascii():
            if re.search(r"\b" + re.escape(alias) + r"\b", title):
                return True
        elif alias in title:
            return True
    return False


def _selection_score(view: dict, skill: str, raw: float) -> float:
    """选步排序分：推荐分 + 技能贴合修正（标题命中/主技能优先，泛技能条目降权）。"""
    score = raw
    title = view["title"].lower()
    if _alias_hit(title, skill):
        score += 0.08
    skills = view["skills"] or []
    if skills and skills[0] == skill:
        score += 0.03
    elif skill in skills[:2]:
        score += 0.02
    score -= 0.015 * min(4, max(0, len(skills) - 1))
    if view["item_type"] == "course":
        extra = view.get("extra") or {}
        if safe_float(extra.get("duration_minutes")) > 0:
            score += 0.05
        if "入口" in view["title"] or "seed" in title:
            score -= 0.04
    return score


def _primary_skill(view: dict, active: set[str]) -> str | None:
    """条目的主技能：课程用证据化固定主技能，非课程用活跃技能贴合度。

    v1.4 的问题是课程主技能随活跃集变化：Kubernetes 教程在 DevOps 不活跃时
    被算成 Backend。v1.5 课程主技能独立于活跃集判定，路线课程步必须主技能命中。
    """
    if view["item_type"] == "course":
        return _course_primary(view) or None
    candidates = [s for s in (view["skills"] or []) if s in active]
    if not candidates:
        return None
    order = {s: i for i, s in enumerate(view["skills"] or [])}
    return sorted(candidates,
                  key=lambda s: (-_selection_score(view, s, 0.0), order.get(s, 99), s))[0]


def _select_skill_steps(skill: str, views: list[dict], built: dict,
                        radar_map: dict, cert_entries_rec: list[dict],
                        cert_codes_by_item: dict[str, list[str]],
                        dependents: dict, variant: str,
                        is_new: bool,
                        primary_map: dict | None = None) -> tuple[list[dict], dict]:
    """为单个技能选步：课程（存活）→ 项目 → 深化；学完的计入进度。"""
    mastery = built["mastery"].get(skill, 0.0)
    band = band_of(mastery)
    desired = DESIRED_DIFFICULTY[band]
    def _pool_ok(v):
        if skill not in (v["skills"] or []):
            return False
        if v["item_type"] == "course":
            primary = (primary_map or {}).get(v["id"]) or _course_primary(v)
            return primary == skill
        return not primary_map or primary_map.get(v["id"]) in (None, skill)

    pool = [v for v in views if _pool_ok(v)
            and v["item_type"] in LEARNABLE_TYPES
            and not v["state"]["skipped"] and _liveness(v) != "dead"]
    scored = {v["id"]: _score_candidate(v, built, {}, cert_entries_rec) for v in pool}

    def raw(v):
        return scored[v["id"]]["raw"]

    def sraw(v):
        return _selection_score(v, skill, raw(v))

    def certs_of(v):
        return cert_codes_by_item.get(v["id"], [])

    steps: list[dict] = []
    used: set[str] = set()
    notes = {"missing_course": False}

    # --- 课程：只选存活链接；学完的课程作为已完成步骤计入进度 ---
    courses = [v for v in pool if v["item_type"] == "course" and _liveness(v) == "alive"]
    completed_courses = sorted([v for v in courses if v["state"]["completed"]],
                               key=lambda v: (v["difficulty_idx"], -sraw(v), v["title"], v["id"]))
    included_completed = [v for v in completed_courses if v["difficulty_idx"] <= desired][:2]
    if not included_completed and completed_courses:
        included_completed = completed_courses[:1]
    for view in included_completed:
        steps.append(_make_step(view, skill, "course", "", built, radar_map,
                                scored[view["id"]], cert_codes=certs_of(view),
                                dependents=dependents, is_new=is_new))
        used.add(view["id"])
    incomplete = [v for v in courses if not v["state"]["completed"] and v["id"] not in used]
    picked: list[dict] = []
    if variant == "fast":
        if incomplete:
            def fast_key(v):
                diff = v["difficulty_idx"]
                tier = 0 if diff == desired else (1 if diff > desired else 2)
                return (tier, _est_hours(v), -sraw(v), v["title"], v["id"])
            picked = [sorted(incomplete, key=fast_key)[0]]
    else:
        targets = [desired] + ([desired + 1] if desired < 2 else [])
        for target in targets:
            exact = [v for v in incomplete if v["difficulty_idx"] == target
                     and v["id"] not in {p["id"] for p in picked}]
            if exact:
                picked.append(sorted(exact, key=lambda v: (-sraw(v), v["title"], v["id"]))[0])
            elif target == desired:
                above = [v for v in incomplete if v["difficulty_idx"] > target
                         and v["id"] not in {p["id"] for p in picked}]
                if above:
                    picked.append(sorted(above, key=lambda v: (v["difficulty_idx"],
                                                               -sraw(v), v["title"], v["id"]))[0])
                else:
                    below = [v for v in incomplete if v["difficulty_idx"] < target
                             and v["id"] not in {p["id"] for p in picked}]
                    if below and not included_completed:
                        picked.append(sorted(below, key=lambda v: (-v["difficulty_idx"],
                                                                   -sraw(v), v["title"], v["id"]))[0])
    for view in picked:
        steps.append(_make_step(view, skill, "course", "", built, radar_map,
                                scored[view["id"]], cert_codes=certs_of(view),
                                dependents=dependents, is_new=is_new))
        used.add(view["id"])
    if not steps:
        notes["missing_course"] = True
        substitutes = [v for v in pool if v["item_type"] in ("video", "news", "tool", "paper")]
        if substitutes:
            view = sorted(substitutes,
                          key=lambda v: (abs(v["difficulty_idx"] - desired),
                                         -sraw(v), v["title"], v["id"]))[0]
            steps.append(_make_step(view, skill, "learn", "", built, radar_map,
                                    scored[view["id"]], cert_codes=certs_of(view),
                                    dependents=dependents, is_new=is_new,
                                    extra_reasons=["暂无存活课程，先用这条打基础"]))
            used.add(view["id"])

    # --- 项目实战：学完的项目计入进度，否则选最贴合难度的一条 ---
    projects = [v for v in pool if v["item_type"] == "project" and v["id"] not in used]
    if projects:
        done_projects = [v for v in projects if v["state"]["completed"]]
        if done_projects:
            view = sorted(done_projects, key=lambda v: (-sraw(v), v["title"], v["id"]))[0]
        else:
            target = min(2, desired + 1)
            view = sorted(projects, key=lambda v: (abs(v["difficulty_idx"] - target),
                                                   -sraw(v), v["title"], v["id"]))[0]
        steps.append(_make_step(view, skill, "project", "project", built, radar_map,
                                scored[view["id"]], cert_codes=certs_of(view),
                                dependents=dependents, is_new=is_new))
        used.add(view["id"])

    # --- 深化材料（完整版）：论文/视频/资讯/工具，难度不低于当前目标 ---
    if variant == "full":
        deep = [v for v in pool if v["item_type"] in ("paper", "video", "news", "tool")
                and v["id"] not in used]
        non_interview = [v for v in deep
                         if not any(k in f"{v['title']} {v['summary']}".lower()
                                    for k in INTERVIEW_KEYWORDS)]
        if non_interview:
            deep = non_interview
        if deep:
            done_deep = [v for v in deep if v["state"]["completed"]]
            if done_deep:
                view = sorted(done_deep, key=lambda v: (-sraw(v), v["title"], v["id"]))[0]
            else:
                type_rank = {"paper": 0, "video": 1, "tool": 2, "news": 3}
                view = sorted(deep, key=lambda v: (0 if v["difficulty_idx"] >= desired else 1,
                                                   type_rank.get(v["item_type"], 4),
                                                   -sraw(v), v["title"], v["id"]))[0]
            steps.append(_make_step(view, skill, "deepening", "", built, radar_map,
                                    scored[view["id"]], cert_codes=certs_of(view),
                                    dependents=dependents, is_new=is_new))
            used.add(view["id"])
    return steps, notes


def _weekly_plan(steps: list[dict], hours_per_week: float, start: date) -> dict:
    """剩余步骤按每周投入小时排周；返回周分组与预计完成日期。"""
    hpw = max(0.5, float(hours_per_week or DEFAULT_HOURS_PER_WEEK))
    remaining = [s for s in steps if not s["completed"]]
    remaining_hours = round(sum(s["est_hours"] for s in remaining), 2)
    weeks: dict[int, dict] = {}
    offset = 0.0
    for step in remaining:
        week = int(offset // hpw) + 1
        step["week"] = week
        end_offset = offset + step["est_hours"]
        step["spans_weeks"] = int((end_offset - 1e-9) // hpw) + 1 > week
        bucket = weeks.setdefault(week, {"week": week, "step_ids": [],
                                         "titles": [], "hours": 0.0})
        bucket["step_ids"].append(step["id"])
        bucket["titles"].append(step["title"])
        bucket["hours"] = round(bucket["hours"] + step["est_hours"], 2)
        offset = end_offset
    if remaining_hours > 0:
        finish = start + timedelta(days=math.ceil(remaining_hours / hpw * 7))
        total_weeks = math.ceil(remaining_hours / hpw)
    else:
        finish = start
        total_weeks = 0
    first_week_finish = 0
    acc = 0.0
    for step in remaining:
        acc += step["est_hours"]
        if acc <= hpw + 1e-9:
            first_week_finish += 1
        else:
            break
    week_list = []
    for week_no in range(1, total_weeks + 1):
        if week_no in weeks:
            week_list.append(weeks[week_no])
        else:
            week_list.append({"week": week_no, "step_ids": [],
                              "titles": ["继续上周的跨周步骤"], "hours": 0.0,
                              "continuation": True})
    return {"hours_per_week": hpw, "remaining_hours": remaining_hours,
            "total_weeks": total_weeks, "projected_finish_date": finish.isoformat(),
            "first_week_finish_count": first_week_finish,
            "weeks": week_list}


def build_route(items, state_map: dict | None = None, profile: dict | None = None,
                radar=None, certs=None, variant: str = "full",
                hours_per_week: float = DEFAULT_HOURS_PER_WEEK,
                gap_threshold: float = GAP_THRESHOLD,
                now=None, previous_route: dict | None = None,
                built: dict | None = None, rules=None,
                include_archived: bool = False) -> dict:
    """生成完整个性化推荐路线（分阶段、自适应、带周计划）。

    items 可为 LearningItem 列表或站点 dict 列表；radar 可传富集雷达行
    （含 delta7/trend）；previous_route 传入上一版路线时，新进路线的
    技能步骤标 is_new（雷达刷新插入的新差距技能）。
    v1.6：rules 隐藏与归档条目不进路线候选（已学完的保留计入进度）。
    """
    from datetime import datetime, timezone
    now = now or datetime.now(timezone.utc)
    variant = "fast" if str(variant).lower() == "fast" else "full"
    built = built or build_profile(items, state_map, profile,
                                   radar=radar, now=now)
    from .recommend import exclusion_ids
    exclude, excl_info = exclusion_ids(items, rules=rules,
                                       include_archived=include_archived, now=now)
    views = [v for v in built["views"]
             if v["state"]["completed"] or v["id"] not in exclude]
    prof = built["profile"]
    radar_map = _radar_map(items, views, radar, prof, now)
    mastery = built["mastery"]
    notes: list[str] = []

    effective_role = prof["role"] or DEFAULT_ROLE
    if not prof["role"]:
        notes.append(f"未设目标岗位，路线按默认岗位「{DEFAULT_ROLE}」生成；"
                     "在学习画像里选岗位后会按你的目标重排")
    elif effective_role not in ROLE_SKILLS:
        notes.append(f"岗位「{effective_role}」不在岗位技能映射中，"
                     "路线按证书与市场差距生成")
    role_skills = [s for s in ROLE_SKILLS.get(effective_role, []) if s in _ROUTE_SKILL_SET]

    cert_entries = _cert_entries_route(views, certs)
    resolved_certs, cert_notes = _resolve_target_certs(cert_entries, prof["target_certs"])
    notes.extend(cert_notes)
    cert_skills: set[str] = set()
    for cert in resolved_certs:
        cert_skills.update(cert["skills"])

    def _gap_sort(skill: str):
        row = radar_map[skill]
        delta = row.get("delta7")
        return (-safe_float(row.get("share")),
                -(delta if isinstance(delta, (int, float)) else 0), skill)

    radar_gap_skills = sorted(
        [s for s, row in radar_map.items()
         if s in _ROUTE_SKILL_SET
         and safe_float(row.get("share")) >= float(gap_threshold)
         and mastery.get(s, 0.0) < SATISFIED_MASTERY
         and not (isinstance(row.get("delta7"), (int, float)) and row["delta7"] <= -5)],
        key=_gap_sort)[:5]
    if variant == "fast":
        fast_skills = {s for s in radar_gap_skills
                       if safe_float(radar_map[s].get("share")) >= float(gap_threshold)}
        desired = _closure(fast_skills | cert_skills)
        notes.append("快速版：只排高差距与证书必需技能，每技能选最短存活课程")
    else:
        desired = _closure(set(role_skills) | cert_skills | set(radar_gap_skills))
    satisfied = {s for s in desired if mastery.get(s, 0.0) >= SATISFIED_MASTERY}
    active = desired - satisfied
    dependents = _dependents_map(desired)
    ordered_skills = _topo_order(active, satisfied, radar_map)
    topo_index = {s: i for i, s in enumerate(ordered_skills)}

    def _depth(skill: str, seen: frozenset = frozenset()) -> int:
        if skill in seen:
            return 0
        prereqs = SKILL_DEPS.get(skill, [])
        if not prereqs:
            return 0
        return 1 + max(_depth(pre, seen | {skill}) for pre in prereqs)

    foundation_skills = {s for s in active
                         if dependents.get(s) and band_of(mastery.get(s, 0.0)) == 0
                         and _depth(s) <= 1}

    previous_skills: set[str] = set()
    if previous_route:
        previous_skills = {str(s) for s in (previous_route.get("target_skills") or [])}
        if not previous_skills:
            previous_skills = {str(s.get("skill")) for s in previous_route.get("steps") or []}
    new_skills = {s for s in active if previous_skills and s not in previous_skills}

    cert_entries_rec = _recommend_cert_entries(views, certs)
    by_url = {normalize_url(v["url"]): v for v in views}
    by_title = {v["title"]: v for v in views}
    cert_codes_by_item: dict[str, list[str]] = {}
    for cert in resolved_certs:
        for prep in cert["prep_courses"]:
            matched = by_url.get(normalize_url(str(prep.get("url") or ""))) \
                or by_title.get(str(prep.get("title") or ""))
            if matched:
                cert_codes_by_item.setdefault(matched["id"], []).append(cert["code"])

    stage_steps: dict[str, list[dict]] = {key: [] for key, _ in STAGES}
    skill_notes: dict[str, dict] = {}
    selected_ids: set[str] = set()

    primary_map = {v["id"]: _primary_skill(v, active) for v in views
                   if v["item_type"] in LEARNABLE_TYPES}
    for skill in ordered_skills:
        steps, snote = _select_skill_steps(
            skill, views, built, radar_map, cert_entries_rec,
            cert_codes_by_item, dependents, variant, skill in new_skills,
            primary_map=primary_map)
        skill_notes[skill] = snote
        skill_stage = "foundation" if skill in foundation_skills else "core"
        for step in steps:
            if step["id"] in selected_ids:
                continue
            if step["stage"] != "project":
                step["stage"] = skill_stage
            step["_topo"] = topo_index[skill]
            stage_steps[step["stage"]].append(step)
            selected_ids.add(step["id"])

    # --- 证书备考阶段：按备考映射顺序；已在路线中的课作检查点（不重复计数） ---
    cert_stage_summaries: list[dict] = []
    cert_checkpoints: list[dict] = []
    for cert in resolved_certs:
        code = cert["code"]
        prep = cert["prep_courses"]
        done = 0
        for idx, course in enumerate(prep):
            matched = by_url.get(normalize_url(str(course.get("url") or ""))) \
                or by_title.get(str(course.get("title") or ""))
            if matched and matched["state"]["completed"]:
                done += 1
            if matched and matched["id"] in selected_ids:
                cert_checkpoints.append({
                    "cert_code": code, "prep_index": idx, "item_id": matched["id"],
                    "step_id": matched["id"], "title": matched["title"],
                    "url": matched["url"], "counted": False,
                    "status": "completed" if matched["state"]["completed"] else "pending",
                    "label": f"{code} 备考第 {idx + 1} 门（已在路线中）"})
                continue
            skill = next((s for s in cert["skills"] if s in active), None) \
                or (cert["skills"][0] if cert["skills"] else "AI")
            if matched and not matched["state"]["skipped"] and _liveness(matched) != "dead":
                scored = _score_candidate(matched, built, {}, cert_entries_rec)
                step = _make_step(matched, skill, "cert_prep", "cert", built,
                                  radar_map, scored, cert_codes=[code],
                                  dependents=dependents, is_new=skill in new_skills)
            elif matched:
                substitutes = [v for v in views
                               if v["item_type"] == "course" and _liveness(v) == "alive"
                               and not v["state"]["skipped"] and v["id"] not in selected_ids
                               and _course_primary(v) in set(cert["skills"])]
                if not substitutes:
                    cert_checkpoints.append({
                        "cert_code": code, "prep_index": idx, "item_id": matched["id"],
                        "step_id": "", "title": matched["title"], "url": matched["url"],
                        "counted": False, "status": "skipped",
                        "label": f"{code} 备考第 {idx + 1} 门（已跳过/失效，暂无替代）"})
                    continue
                view = sorted(substitutes,
                              key=lambda v: (-_score_candidate(v, built, {}, cert_entries_rec)["raw"],
                                             v["title"], v["id"]))[0]
                scored = _score_candidate(view, built, {}, cert_entries_rec)
                step = _make_step(view, skill, "cert_prep", "cert", built,
                                  radar_map, scored, cert_codes=[code],
                                  dependents=dependents, is_new=skill in new_skills,
                                  extra_reasons=["备考替代：原备考课已跳过或失效"])
            else:
                title = str(course.get("title") or "")
                url = str(course.get("url") or "")
                step = {
                    "id": "prep:" + normalize_url(url), "item_id": "prep:" + normalize_url(url),
                    "title": title, "url": url, "source": "certs",
                    "platform": str(course.get("platform") or "证书备考"),
                    "item_type": "course", "skill": skill, "skills": [skill],
                    "difficulty": "进阶", "difficulty_idx": 1,
                    "kind": "cert_prep", "stage": "cert",
                    "est_hours": EST_HOURS_DEFAULTS["course"],
                    "status": "pending", "completed": False, "read": False,
                    "score": 0.0, "raw_score": 0.0, "components": {},
                    "reasons": [f"{code} 备考映射课程"],
                    "reason": f"{code} 备考映射课程",
                    "market_heat": _market_heat(skill, radar_map),
                    "cert_codes": [code], "is_new": skill in new_skills,
                    "external": True, "week": None, "is_current": False,
                }
            step["_topo"] = topo_index.get(skill, len(topo_index))
            step["_prep_index"] = idx
            stage_steps["cert"].append(step)
            selected_ids.add(step["id"])
        if prep:
            cert_stage_summaries.append({
                "code": code, "title": cert["title"], "done": done,
                "total": len(prep), "label": f"{code} 备考进度 {done}/{len(prep)}",
                "replaced_from": cert.get("replaced_from", "")})

    # --- 面试冲刺：面试类条目优先，其次高热差距技能的复盘材料 ---
    high_heat = {s for s, row in radar_map.items()
                 if safe_float(row.get("share")) >= 0.30
                 and mastery.get(s, 0.0) < SATISFIED_MASTERY}
    interview_candidates = []
    for view in views:
        if view["item_type"] not in LEARNABLE_TYPES or view["state"]["skipped"] \
                or _liveness(view) == "dead" or view["id"] in selected_ids:
            continue
        text = f"{view['title']} {view['summary']} {' '.join(view['tags'] or [])}".lower()
        keyword = any(k in text for k in INTERVIEW_KEYWORDS)
        heat_skills = [s for s in (view["skills"] or []) if s in high_heat]
        reviewish = any(k in text for k in REVIEW_KEYWORDS)
        if not keyword and not (heat_skills and reviewish
                                and view["item_type"] in ("news", "video", "paper", "project")):
            continue
        skill = heat_skills[0] if heat_skills else next(
            (s for s in (view["skills"] or []) if s in active), None)
        if skill is None:
            skill = next((s for s in (view["skills"] or []) if s in _ROUTE_SKILL_SET),
                         ordered_skills[0] if ordered_skills else "AI")
        scored = _score_candidate(view, built, {}, cert_entries_rec)
        interview_candidates.append((0 if keyword else 1, view, skill, scored))
    interview_candidates.sort(key=lambda t: (t[0], -t[3]["raw"], t[1]["title"], t[1]["id"]))
    for _, view, skill, scored in interview_candidates[:2 if variant == "fast" else 3]:
        step = _make_step(view, skill, "interview", "interview", built, radar_map,
                          scored, cert_codes=cert_codes_by_item.get(view["id"], []),
                          dependents=dependents, is_new=skill in new_skills)
        step["_topo"] = topo_index.get(skill, len(topo_index))
        stage_steps["interview"].append(step)
        selected_ids.add(step["id"])

    # --- 阶段内排序 + 全局编号 + 进度 ---
    stages: list[dict] = []
    all_steps: list[dict] = []
    for key, label in STAGES:
        steps = stage_steps[key]
        if key == "cert":
            steps.sort(key=lambda s: (s.get("_prep_index", 0), s["title"], s["id"]))
        else:
            steps.sort(key=lambda s: (s.get("_topo", 0),
                                      _SLOT_ORDER.get(s["kind"], 9),
                                      s["difficulty_idx"],
                                      -s["raw_score"], s["title"], s["id"]))
        if not steps and key != "cert":
            continue
        if key == "cert" and not steps and not cert_checkpoints:
            continue
        done_count = sum(1 for s in steps if s["completed"])
        stages.append({
            "key": key, "label": label, "steps": steps,
            "total": len(steps), "completed": done_count,
            "progress_pct": round(done_count / len(steps), 4) if steps else 0.0,
            "hours": round(sum(s["est_hours"] for s in steps), 2),
            "remaining_hours": round(sum(s["est_hours"] for s in steps
                                         if not s["completed"]), 2),
            "checkpoints": cert_checkpoints if key == "cert" else [],
            "cert_summaries": cert_stage_summaries if key == "cert" else [],
        })
        all_steps.extend(steps)

    current = next((s for s in all_steps if not s["completed"]), None)
    for number, step in enumerate(all_steps, 1):
        step["step"] = number
        step["step_number"] = number
        step["is_current"] = current is not None and step["id"] == current["id"]
        if step["is_current"]:
            step["status"] = "current"
        step.pop("_topo", None)
        step.pop("_prep_index", None)

    weekly = _weekly_plan(all_steps, hours_per_week, now.date())
    total_steps = len(all_steps)
    completed_steps = sum(1 for s in all_steps if s["completed"])
    total_hours = round(sum(s["est_hours"] for s in all_steps), 2)

    from ..collectors.courses import course_skill_coverage
    coverage = course_skill_coverage(views)
    skill_summaries = []
    for skill in sorted(desired, key=lambda s: (topo_index.get(s, 999), s)):
        value = mastery.get(skill, 0.0)
        band = band_of(value)
        heat = _market_heat(skill, radar_map)
        step_ids = [s["id"] for s in all_steps if s["skill"] == skill]
        status = "satisfied" if skill in satisfied else ("active" if step_ids else "missing")
        skill_summaries.append({
            "skill": skill, "mastery": value, "band": BAND_LABELS[band],
            "band_idx": band, "share": heat["share"], "mentions": heat["mentions"],
            "delta7": heat["delta7"], "status": status,
            "domestic_share": heat["domestic_share"],
            "domestic_mentions": heat["domestic_mentions"],
            "overseas_share": heat["overseas_share"],
            "overseas_mentions": heat["overseas_mentions"],
            "primary_courses_alive": coverage.get(skill, {}).get("alive", 0),
            "primary_courses_total": coverage.get(skill, {}).get("total", 0),
            "stage": "foundation" if skill in foundation_skills else "core",
            "is_new": skill in new_skills, "step_ids": step_ids,
            "prerequisites": list(SKILL_DEPS.get(skill, [])),
            "dependents": dependents.get(skill, []),
            "missing_course": bool(skill_notes.get(skill, {}).get("missing_course")),
        })
    missing = [s["skill"] for s in skill_summaries if s["status"] == "missing"]
    if missing:
        notes.append("以下技能暂无可用学习材料，路线未排步：" + "、".join(missing))
    no_alive = [s["skill"] for s in skill_summaries if s["missing_course"]]
    if no_alive:
        notes.append("以下技能暂无存活课程（链接未检查或已失效），已用其他材料打基础："
                     + "、".join(no_alive))
    if built["cold_start"]:
        notes.append("冷启动路线：还没有你的学习状态，先按岗位与市场差距排；"
                     "学完几步后路线会按你的掌握度重排")

    current_stage = current["stage"] if current else (stages[-1]["key"] if stages else "")
    return {
        "variant": variant,
        "role": effective_role,
        "cold_start": built["cold_start"],
        "target_skills": sorted(desired),
        "active_skills": ordered_skills,
        "satisfied_skills": sorted(satisfied),
        "new_skills": sorted(new_skills),
        "stages": stages,
        "steps": all_steps,
        "skill_summaries": skill_summaries,
        "course_coverage": coverage,
        "cert_summaries": cert_stage_summaries,
        "progress": {
            "total_steps": total_steps, "completed_steps": completed_steps,
            "progress_pct": round(completed_steps / total_steps, 4) if total_steps else 0.0,
            "total_hours": total_hours,
            "remaining_hours": weekly["remaining_hours"],
            "current_step_id": current["id"] if current else "",
            "current_stage": current_stage,
            "current_stage_label": STAGE_LABELS.get(current_stage, ""),
        },
        "weekly_plan": weekly,
        "notes": notes,
        "profile": prof,
        "hidden_count": excl_info["hidden_count"],
        "archived_count": excl_info["archived_count"],
        "generated_at": now.isoformat(),
    }


def render_route_markdown(route: dict, explain: bool = False) -> str:
    """路线 → Markdown（CLI 输出与简报共用）。"""
    progress = route["progress"]
    weekly = route["weekly_plan"]
    lines = [
        f"# 完整推荐路线 · {route['role']}（{'快速版' if route['variant'] == 'fast' else '完整版'}）",
        "",
        f"进度 {progress['completed_steps']}/{progress['total_steps']} 步"
        f"（{progress['progress_pct']:.0%}）· 剩余约 {progress['remaining_hours']:g} 小时 · "
        f"每周投入 {weekly['hours_per_week']:g} 小时 · "
        f"预计 {weekly['projected_finish_date']} 完成全程",
        "",
    ]
    if route.get("cold_start"):
        lines += ["（冷启动：还没有你的学习状态，先按岗位与市场差距排。）", ""]
    for stage in route["stages"]:
        lines.append(f"## {stage['label']}（{stage['completed']}/{stage['total']} · "
                     f"约 {stage['hours']:g} 小时）")
        lines.append("")
        for step in stage["steps"]:
            mark = "✅" if step["completed"] else ("▶" if step["is_current"] else "·")
            new = "【新增】" if step["is_new"] else ""
            lines.append(f"{mark} 第 {step['step']} 步 {new}[{step['title']}]({step['url']})"
                         f"（{step['skill']} · {step['difficulty']} · 约 {step['est_hours']:g} 小时 · "
                         f"{_heat_text(step['market_heat'])}）")
            for reason in step["reasons"]:
                lines.append(f"   - {reason}")
            if explain and step["components"]:
                comp = "，".join(f"{k} {v}" for k, v in step["components"].items())
                lines.append(f"   - 分量：{comp}")
        for checkpoint in stage.get("checkpoints") or []:
            lines.append(f"   - 检查点：{checkpoint['label']}：{checkpoint['title']}")
        lines.append("")
    if weekly["weeks"]:
        lines += ["## 周计划", ""]
        for week in weekly["weeks"]:
            lines.append(f"- 第 {week['week']} 周：完成 {len(week['step_ids'])} 步"
                         f"（约 {week['hours']:g} 小时）：{'；'.join(week['titles'][:3])}")
        lines.append("")
    if route["notes"]:
        lines += ["## 说明", ""] + [f"- {note}" for note in route["notes"]] + [""]
    return "\n".join(lines)
