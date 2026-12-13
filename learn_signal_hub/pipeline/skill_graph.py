"""技能图谱数据（v1.6）：17 技能依赖图的分层布局与节点详情。

图谱回答「技能之间是什么关系、我卡在哪一层」：
- 节点大小 = 岗位市场占比（雷达 share），颜色 = 掌握度档位；
- 边 = 前置关系（prereq → skill），分层 = 最长前置链深度；
- 节点详情：掌握度证据、差距、路线中该技能的步骤、Top 条目。
布局坐标服务端算好（分层 SVG），公网页与仪表盘共用同一份数据；
另附键盘可达的列表回退（nodes 本身即列表）。
"""
from __future__ import annotations

from .recommend import BAND_LABELS, band_of, build_profile
from .route import ROUTE_SKILLS, SKILL_DEPS


def skill_layers(deps: dict | None = None) -> dict[str, int]:
    """分层 = 最长前置链长度（无前置为 0 层）。"""
    graph = deps or SKILL_DEPS
    memo: dict[str, int] = {}

    def layer(skill: str, seen: frozenset) -> int:
        if skill in memo:
            return memo[skill]
        prereqs = [p for p in graph.get(skill, []) if p not in seen]
        value = 0 if not prereqs else 1 + max(layer(p, seen | {skill}) for p in prereqs)
        memo[skill] = value
        return value

    return {s: layer(s, frozenset()) for s in ROUTE_SKILLS}


def _item_view(item) -> dict:
    if isinstance(item, dict):
        return item
    return {"id": item.id, "title": item.title, "url": item.url,
            "item_type": item.item_type, "platform": item.platform,
            "skills": list(item.skills or []), "heat": item.heat,
            "summary": item.summary, "extra": item.extra or {}}


def build_skill_graph(items, state_map: dict | None = None,
                      profile: dict | None = None, radar: list | None = None,
                      route: dict | None = None, built: dict | None = None,
                      top_items_per_skill: int = 3) -> dict:
    """组装技能图谱：{nodes, edges, layers, width, height}。

    节点字段：skill/layer/x/y/radius/share/mentions/delta7/mastery/band/
    band_label/gap/evidence/route_steps/top_items/prerequisites/dependents。
    """
    from ..skills import enriched_radar
    views = [_item_view(i) for i in items or []]
    if built is None:
        built = build_profile(items, state_map=state_map, profile=profile,
                              radar=radar)
    radar_rows = {r["skill"]: r for r in (radar or enriched_radar(
        items, my_skills=(profile or {}).get("my_skills")))}
    mastery_map = built.get("mastery") or {}
    calibration = built.get("calibration") or {}
    completed_by_skill = built.get("completed_by_skill") or {}
    fav_counts = built.get("fav_counts") or {}
    layers = skill_layers()
    max_layer = max(layers.values()) if layers else 0
    by_layer: dict[int, list[str]] = {}
    for skill in ROUTE_SKILLS:
        by_layer.setdefault(layers[skill], []).append(skill)
    # 层内按市场占比降序排布，占比高的靠上
    for layer_skills in by_layer.values():
        layer_skills.sort(key=lambda s: -float(radar_rows.get(s, {}).get("share") or 0))
    col_w, row_h, pad_x, pad_y = 170, 92, 70, 60
    width = pad_x * 2 + col_w * (max_layer + 1)
    height = pad_y * 2 + row_h * max(1, max(len(v) for v in by_layer.values()))
    route_steps: dict[str, list[dict]] = {}
    for step in (route or {}).get("steps") or []:
        route_steps.setdefault(step.get("skill"), []).append({
            "step": step.get("step"), "title": step.get("title"),
            "stage": step.get("stage"), "completed": bool(step.get("completed")),
            "difficulty": step.get("difficulty"), "est_hours": step.get("est_hours"),
        })
    dependents: dict[str, list[str]] = {s: [] for s in ROUTE_SKILLS}
    edges = []
    for skill, prereqs in SKILL_DEPS.items():
        for pre in prereqs:
            edges.append({"from": pre, "to": skill})
            dependents[pre].append(skill)
    nodes = []
    for skill in ROUTE_SKILLS:
        layer = layers[skill]
        idx = by_layer[layer].index(skill)
        row = radar_rows.get(skill, {})
        share = float(row.get("share") or 0)
        mastery = float(mastery_map.get(skill, 0.0))
        band = band_of(mastery)
        skill_views = [v for v in views if skill in (v.get("skills") or [])]
        skill_views.sort(key=lambda v: -float(v.get("heat") or 0))
        calib = calibration.get(skill) or {}
        nodes.append({
            "skill": skill,
            "layer": layer,
            "x": pad_x + col_w * layer + col_w // 2,
            "y": pad_y + row_h * idx + row_h // 2,
            "radius": round(16 + share * 30, 1),
            "share": share,
            "mentions": int(row.get("mentions") or 0),
            "delta7": row.get("delta7"),
            "domestic_share": float(row.get("domestic_share") or 0),
            "mastery": round(mastery, 4),
            "band": band,
            "band_label": BAND_LABELS[band],
            "gap": bool(row.get("gap")) if row else False,
            "evidence": {
                "completed": len(completed_by_skill.get(skill) or []),
                "favorites": int(fav_counts.get(skill) or 0),
                "evidence_mastery": calib.get("evidence_mastery"),
                "self_rating": calib.get("self_rating") or "",
                "provenance": calib.get("provenance") or "",
            },
            "prerequisites": list(SKILL_DEPS.get(skill, [])),
            "dependents": dependents[skill],
            "route_steps": route_steps.get(skill, []),
            "top_items": [{"id": v.get("id"), "title": v.get("title"),
                           "url": v.get("url"), "item_type": v.get("item_type"),
                           "platform": v.get("platform")}
                          for v in skill_views[:max(0, int(top_items_per_skill))]],
            "item_count": len(skill_views),
        })
    return {"nodes": nodes, "edges": edges,
            "layers": [{"layer": layer, "skills": by_layer[layer]}
                       for layer in sorted(by_layer)],
            "width": width, "height": height,
            "band_labels": list(BAND_LABELS)}
