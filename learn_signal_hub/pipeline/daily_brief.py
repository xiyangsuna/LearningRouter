"""每日学习简报生成器。

把聚合后的条目变成 Markdown 简报：今日信号、主题分组、
学习卡片（含练习题）、今日 3 个小项目建议、学习路径入口。
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from ..collectors import collect_all
from ..collectors.rss_aggregator import dedup_items, tag_item
from ..models import ITEM_TYPE_LABELS, LearningItem
from ..skills import enriched_radar, radar_non_skill, skill_gap
from .learning import LEARNABLE_TYPES, make_card, project_ideas
from .scoring import diverse_top, rank_items

# 简报频道小节顺序与标题（岗位雷达单独成节）
BRIEF_CHANNELS = [
    ("news", "今日资讯"), ("paper", "今日论文"), ("project", "今日项目"),
    ("tool", "今日工具与模型"), ("video", "今日视频"),
]

ROOT = Path(__file__).resolve().parents[2]


def load_sample_items() -> list[LearningItem]:
    """全部信息源的离线样例 + 补充样例条目，去重后返回。"""
    items, _ = collect_all(sample=True)
    sample_json = ROOT / "sample_data" / "sample_items.json"
    if sample_json.exists():
        for row in json.loads(sample_json.read_text(encoding="utf-8")):
            items.append(tag_item(LearningItem.from_dict(row)))
    return dedup_items(items)


def render_brief(items: list[LearningItem],
                 interests: list[str] | dict[str, float] | None = None,
                 today: str | None = None, top_n: int = 10,
                 personal_weights: dict[str, float] | None = None,
                 my_skills: list[str] | None = None,
                 profile: dict | None = None,
                 state_map: dict | None = None,
                 health: list[dict] | None = None,
                 rules=None, include_archived: bool = False) -> str:
    today = today or date.today().isoformat()
    # v1.6：规则隐藏与归档条目退出简报精选/频道（计数如实标注）；
    # 置顶条目在精选排序中优先。
    from .recommend import exclusion_ids
    exclude, excl_info = exclusion_ids(items, rules=rules,
                                       include_archived=include_archived)
    pinned = set(excl_info["pinned_ids"])
    visible = [i for i in items if i.id not in exclude]
    ranked_all = rank_items(visible, interests, personal_weights=personal_weights)
    ranked_all.sort(key=lambda pair: (0 if pair[0].id in pinned else 1, -pair[1]))
    # 精选只排可学信号且同源限额：岗位走下方雷达小节，不占学习信号位
    # （限额后岗位高分会挤进来，实测出现过同公司岗位占位）；
    # 用户规则置顶的条目不受限额影响，优先保留。
    pinned_ranked = [pair for pair in ranked_all if pair[0].id in pinned]
    rest_ranked = [pair for pair in ranked_all
                   if pair[0].id not in pinned and pair[0].item_type != "job"]
    ranked = (pinned_ranked + diverse_top(
        rest_ranked, max(0, top_n - len(pinned_ranked))))[:top_n]
    from .events import cluster_events, event_metrics
    events, item_event = cluster_events(items, state_map=state_map)
    metrics = event_metrics(items, events)
    event_by_id = {e["id"]: e for e in events}
    filter_note = ""
    if excl_info["hidden_count"] or excl_info["archived_count"]:
        filter_note = (f"已按规则隐藏 {excl_info['hidden_count']} 条 · "
                       f"已归档 {excl_info['archived_count']} 条（超过 180 天，"
                       "可在站点开启「含归档」查看）。")
    lines = [f"# 每日学习简报 · {today}", "",
             f"共聚合 {len(items)} 条学习信号，合并为 {metrics['events']} 个事件"
             f"（{metrics['clusters']} 组同一事件多来源），按热度、新鲜度、你的兴趣和个人反馈排序，精选 {len(ranked)} 条（同源限额，避免单一来源刷屏）。"
             + (f" {filter_note}" if filter_note else ""), ""]
    # 个性化推荐：根据学习情况（掌握度/兴趣/路径/证书目标）算今日 Top 5 + 复习提醒
    from .recommend import recommend_bundle
    effective_profile = dict(profile or {})
    if my_skills and not effective_profile.get("my_skills"):
        effective_profile["my_skills"] = list(my_skills)
    bundle = recommend_bundle(items, state_map=state_map,
                              profile=effective_profile, top_n=5,
                              rules=rules, include_archived=include_archived)
    lines += ["## 今日为你推荐", ""]
    if bundle["cold_start"]:
        lines.append("（冷启动：还没有你的学习状态，先按市场热度与岗位需求排序；"
                     "收藏、标已读、学完几条后会越来越懂你。）")
    for rank, rec in enumerate(bundle["recommendations"], 1):
        lines.append(f"{rank}. **[{rec['title']}]({rec['url']})**"
                     f"（{rec['platform']} · 推荐分 {rec['score']}）")
        for reason in rec["reasons"]:
            lines.append(f"   - {reason}")
    if bundle["continue_learning"]:
        lines += ["", "### 继续学习", ""]
        for entry in bundle["continue_learning"][:3]:
            lines.append(f"- **[{entry['title']}]({entry['url']})**（{entry['reason']}）")
    queue = bundle.get("review_queue") or []
    lines += ["", f"## 今日复习 {len(queue)} 条", ""]
    if queue:
        for entry in queue[:5]:
            lines.append(f"- **[{entry['title']}]({entry['url']})**（{entry['reason']}，"
                         f"间隔 {entry['interval_days']} 天）")
    else:
        lines.append("- 今天没有到期的复习；学完一条后会自动进入 1/3/7/14/30 天复习阶梯。")
    stale = [r for r in bundle["review_reminders"] if r.get("kind") == "favorite_stale"]
    if stale:
        lines += ["", "### 收藏待看", ""]
        for entry in stale[:3]:
            lines.append(f"- **[{entry['title']}]({entry['url']})**（{entry['reason']}）")
    if bundle.get("cert_recommendations"):
        lines += ["", "### 推荐考取", ""]
        for cert in bundle["cert_recommendations"][:3]:
            lines.append(f"- **{cert['code']} {cert['title']}**（推荐分 {cert['score']}）："
                         + "；".join(cert["reasons"][:2]))
    if bundle["cert_progress"]:
        lines += ["", "### 证书备考进度", ""]
        for prog in bundle["cert_progress"][:3]:
            nxt = f"，下一步：[{prog['next']['title']}]({prog['next']['url']})" \
                if prog.get("next") else "，备考课程已全部学完"
            lines.append(f"- {prog['label']}{nxt}")
    # 完整推荐路线进度：当前阶段、完成率、下 3 步与周计划
    try:
        from .route import build_route
        route = build_route(items, state_map=state_map,
                            profile=effective_profile,
                            radar=enriched_radar(
                                items, my_skills=effective_profile.get("my_skills")),
                            rules=rules, include_archived=include_archived)
    except Exception:
        route = None
    if route and route["progress"]["total_steps"]:
        prog = route["progress"]
        weekly = route["weekly_plan"]
        finish = weekly["projected_finish_date"]
        y, m, d = finish[:4], int(finish[5:7]), int(finish[8:10])
        lines += ["", "## 学习路线进度", "",
                  f"目标岗位 {route['role']} · 当前阶段 {prog['current_stage_label']} · "
                  f"已完成 {prog['completed_steps']}/{prog['total_steps']} 步"
                  f"（{prog['progress_pct']:.0%}）· 剩余约 {prog['remaining_hours']:g} 小时", "",
                  f"本周路线：完成 {weekly['first_week_finish_count']} 步，"
                  f"预计 {y} 年 {m} 月 {d} 日完成全程"
                  f"（每周投入 {weekly['hours_per_week']:g} 小时）。", "",
                  "接下来 3 步：", ""]
        upcoming = [s for s in route["steps"] if not s["completed"]][:3]
        for step in upcoming:
            lines.append(f"- 第 {step['step']} 步 [{step['title']}]({step['url']})"
                         f"（{step['skill']} · {step['difficulty']} · "
                         f"约 {step['est_hours']:g} 小时）— {step['reason']}")
        lines.append("")
        lines.append("完整路线：运行 `python3 -m learn_signal_hub.cli route` 查看全部阶段与周计划。")
    try:
        from .weekly import build_weekly, render_weekly_markdown
        weekly = build_weekly(items, state_map=state_map, profile=effective_profile,
                              radar=enriched_radar(items, my_skills=effective_profile.get("my_skills")),
                              route=route, health=health)
        lines += ["", render_weekly_markdown(weekly)]
    except Exception:
        pass
    alerts = []
    for row in health or []:
        streak = int(row.get("failure_streak_days") or 0)
        rate = row.get("success_rate_7d")
        if streak >= 2:
            alerts.append(f"{row.get('source')} 已连续失败 {streak} 天")
        elif isinstance(rate, (int, float)) and rate < 0.5 and int(row.get("attempts_7d") or 0) >= 2:
            alerts.append(f"{row.get('source')} 近 7 天成功率 {rate:.0%}")
    if alerts:
        lines += ["", "## 来源健康提醒", ""]
        for alert in alerts:
            lines.append(f"- {alert}，相关频道可能降级为样例或旧数据。")
    lines += ["", "## 今日学习信号", ""]
    for rank, (item, score) in enumerate(ranked, 1):
        tags = "、".join(item.tags) if item.tags else "未分类"
        event = event_by_id.get(item_event.get(item.id, ""), {})
        event_note = f" · 同一事件 {event['count']} 个来源" if event.get("count", 1) >= 2 else ""
        lines.append(f"{rank}. **[{item.title}]({item.url})**（{item.platform or item.source} · "
                     f"{ITEM_TYPE_LABELS.get(item.item_type, item.item_type)} · {tags} · 分数 {score}{event_note}）")
        if item.summary:
            lines.append(f"   - {item.summary}")
    # 分频道小节：按类型取各自 Top 3（岗位走雷达、课程证书单独成节）
    all_ranked = ranked_all
    for item_type, heading in BRIEF_CHANNELS:
        channel = [(i, s) for i, s in all_ranked if i.item_type == item_type][:3]
        if not channel:
            continue
        lines += ["", f"## {heading}", ""]
        for item, score in channel:
            lines.append(f"- **[{item.title}]({item.url})**（{item.platform or item.source} · 分数 {score}）")
            if item.summary:
                lines.append(f"  - {item.summary}")
    radar = enriched_radar(items, my_skills=my_skills)
    if radar:
        job_total = sum(1 for i in items if i.item_type == "job")
        lines += ["", "## 岗位技能雷达", "",
                  f"近 {job_total} 条岗位信号中，技能需求 Top {len(radar)}（学什么先看市场要什么）：", ""]
        for row in radar:
            delta = row.get("delta7")
            trend_note = ""
            if delta is not None:
                trend_note = f"，近 7 天 {'▲' if delta > 0 else '▼' if delta < 0 else '—'}{abs(delta)}"
            gap_note = "（我的差距）" if row.get("gap") else ""
            lines.append(f"- **{row['skill']}**：{row['mentions']} 次提及（{row['share']:.0%}）{trend_note}{gap_note}")
        domestic = enriched_radar(items, my_skills=my_skills, region="domestic")
        overseas = enriched_radar(items, my_skills=my_skills, region="overseas")
        if domestic:
            lines.append("- 国内岗位（V2EX 酷工作）Top：" +
                         "、".join(f"{r['skill']} {r['mentions']} 次（{r['share']:.0%}）"
                                   for r in domestic[:5]))
        if overseas:
            lines.append("- 海外岗位 Top：" +
                         "、".join(f"{r['skill']} {r['mentions']} 次（{r['share']:.0%}）"
                                   for r in overseas[:5]))
        non_skill = radar_non_skill(items)
        if non_skill:
            lines.append("- 非技能要求（不进排名）：" +
                         "、".join(f"{r['skill']} {r['mentions']} 次" for r in non_skill))
        gaps = skill_gap(items, my_skills)
        if gaps:
            lines += ["", "### 我的技能差距", "",
                      "市场在要、你还没标记掌握的技能（学习路径已优先排这些）：", ""]
            for row in gaps:
                lines.append(f"- **{row['skill']}**：{row['mentions']} 次提及（{row['share']:.0%}）")
    courses_certs = [(i, s) for i, s in all_ranked if i.item_type in ("course", "cert")][:5]
    if courses_certs:
        lines += ["", "## 课程与证书动态", ""]
        for item, score in courses_certs:
            note = ""
            if item.item_type == "cert" and item.extra.get("status") == "retired":
                note = f"（⚠ 已退役，替代：{item.extra.get('replaced_by', '')}）"
            if item.item_type == "course" and item.extra.get("liveness_status") == "dead":
                note = "（链接已失效）"
            lines.append(f"- **[{item.title}]({item.url})**（{item.platform or item.source}{note}）")
        # 证书备考映射：挑在考证书里与差距技能最相关的两张给出备考课
        gap_names = {g["skill"] for g in skill_gap(items, my_skills)}
        active_certs = [i for i in items if i.item_type == "cert"
                        and i.extra.get("status") != "retired"
                        and i.extra.get("prep_courses")]
        active_certs.sort(key=lambda i: -len(gap_names & set(i.extra.get("cert_skills") or [])))
        for cert in active_certs[:2]:
            prep = cert.extra.get("prep_courses") or []
            lines.append(f"- {cert.extra.get('code', '')} 备考：" +
                         "、".join(f"[{p['title']}]({p['url']})" for p in prep[:3]))
    lines += ["", "## 按主题分组", ""]
    groups: dict[str, list[str]] = defaultdict(list)
    for item, _ in ranked:
        for tag in item.tags or ["未分类"]:
            groups[tag].append(item.title)
    for tag in sorted(groups):
        lines.append(f"- **{tag}**：{'；'.join(groups[tag])}")
    lines += ["", "## 学习卡片（精选前 3 条）", ""]
    learnable_ranked = [(i, s) for i, s in all_ranked if i.item_type in LEARNABLE_TYPES]
    for item, _ in learnable_ranked[:3]:
        card = make_card(item)
        lines += [f"### {card['title']}", "",
                  f"- 一句话：{card['one_liner']}",
                  f"- 为什么值得学：{card['why']}",
                  f"- 难度：{card['difficulty']} · 前置：{'；'.join(card['prerequisites'])}",
                  "- 要点：" + "；".join(card["key_points"]),
                  f"- 小练习：{card['exercises'][0]}", ""]
    lines += ["## 今日 3 个小项目建议", ""]
    for n, idea in enumerate(project_ideas([i for i, _ in ranked]), 1):
        lines.append(f"{n}. {idea['kind']}：{idea['idea']}")
    lines += ["", "## 学习路径", "",
              "运行 `python3 -m learn_signal_hub.cli route` 生成完整分阶段推荐路线"
              "（基础补齐 → 核心技能 → 项目实战 → 证书备考 → 面试冲刺）；"
              "`path --topic AI --sample` 仍可生成按难度排序的简版路径。", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成每日学习简报（Markdown）")
    parser.add_argument("--sample", action="store_true", help="用离线样例数据，不联网")
    parser.add_argument("--output", help="把简报写到文件，而不是打印")
    parser.add_argument("--interests", default="", help="逗号分隔的兴趣标签，如 AI,Agent,Python")
    args = parser.parse_args(argv)
    items = load_sample_items()
    interests = [s.strip() for s in args.interests.split(",") if s.strip()] or None
    brief = render_brief(items, interests)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(brief, encoding="utf-8")
        print(f"已写入 {args.output}")
    else:
        print(brief)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
