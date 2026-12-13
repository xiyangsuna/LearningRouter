"""学习转化：学习卡片、练习题、小项目想法、学习路径。"""
from __future__ import annotations

from ..models import LearningItem
from .scoring import rank_items
from .summarize import classify_difficulty, summarize_item

DIFFICULTY_ORDER = {"入门": 0, "进阶": 1, "高级": 2}
PROJECT_TEMPLATES = [
    ("工具型", "把「{title}」的核心方法做成一个小 CLI 或脚本，能输入、能输出、带 README。"),
    ("应用型", "围绕「{title}」给 LearningRouter 加一个小功能（如收藏、筛选或摘要），并补测试。"),
    ("学习型", "复刻「{title}」的最小版本，写清楚原理、踩坑和与原版的差异。"),
]


def make_card(item: LearningItem, use_llm: bool = False) -> dict:
    summary = summarize_item(item, use_llm=use_llm)
    return {"id": item.id, "title": item.title, "url": item.url, "source": item.source,
            "source_type": item.source_type, "tags": item.tags, "heat": item.heat,
            **summary, "exercises": generate_exercises(item)}


def generate_exercises(item: LearningItem) -> list[str]:
    topic = item.tags[0] if item.tags else "这个主题"
    return [
        f"用自己的话写 3 句总结「{item.title}」，不许抄原文。",
        f"针对 {topic} 设计一个 1 小时内能做完的小实验，并记录结果。",
        f"列出你对「{item.title}」的 2 个疑问，去原文或官方文档里找答案。",
        f"把今天学到的一个概念讲给别人听（或写成一小段笔记），讲不清的地方就是没懂的地方。",
    ]


def project_ideas(items: list[LearningItem], count: int = 3) -> list[dict]:
    learnable = [i for i in items if i.item_type in LEARNABLE_TYPES]
    ranked = [item for item, _ in rank_items(learnable)][:count]
    ideas = []
    for i, item in enumerate(ranked):
        kind, template = PROJECT_TEMPLATES[i % len(PROJECT_TEMPLATES)]
        ideas.append({"kind": kind, "based_on": item.title, "url": item.url,
                      "idea": template.format(title=item.title)})
    return ideas


LEARNABLE_TYPES = ("news", "paper", "project", "course", "tool", "video")


def learning_path(items: list[LearningItem], topic: str = "",
                  interests: list[str] | None = None,
                  gap_skills: list[str] | None = None,
                  state_map: dict | None = None) -> list[dict]:
    """按主题过滤后，按难度（入门→高级）+ 评分排序成一条学习路径。

    只排可学条目：岗位与证书是决策信号，不进学习步骤（雷达只作提示）。
    死链课程不进路径（学了也打不开）；命中「技能差距」的条目加权提前，
    并在步骤上标注 gap_skills，让用户知道这一步在补什么。
    传入 state_map 时，已学完/不感兴趣的条目退出路径（学完自动解锁下一步）。
    """
    gaps = {str(s) for s in (gap_skills or [])}

    def _done_or_skipped(item) -> bool:
        state = (state_map or {}).get(item.id) or {}
        extra = item.extra or {}
        return bool(state.get("completed") or state.get("skipped")
                    or extra.get("completed") or extra.get("skipped"))

    from .quality import is_archived
    pool = [i for i in items if i.item_type in LEARNABLE_TYPES
            and (i.extra or {}).get("liveness_status") != "dead"
            and not is_archived(i)
            and not _done_or_skipped(i)
            and (not topic or topic in i.tags
                 or topic.lower() in f"{i.title} {i.summary}".lower())]
    scored = dict()
    for item, score in rank_items(pool, interests):
        hits = sorted(gaps & set(item.skills or []))
        scored[item.id] = score + min(0.30, 0.15 * len(hits))
    ordered = sorted(pool, key=lambda i: (DIFFICULTY_ORDER.get(classify_difficulty(i), 1),
                                          -scored.get(i.id, 0)))
    return [{"step": n, "id": i.id, "title": i.title, "url": i.url, "source": i.source,
             "tags": i.tags, "skills": list(i.skills or []),
             "difficulty": classify_difficulty(i),
             "score": scored.get(i.id, 0),
             "gap_skills": sorted(gaps & set(i.skills or [])),
             "goal": f"学完能用自己的话讲清「{i.title}」的核心，并完成卡片里的小练习。"}
            for n, i in enumerate(ordered, 1)]


def render_path_markdown(path: list[dict], topic: str = "") -> str:
    lines = [f"# 学习路径{(' · ' + topic) if topic else ''}", "",
             f"共 {len(path)} 步，按难度从入门到高级排序。", ""]
    for step in path:
        lines += [f"## 第 {step['step']} 步（{step['difficulty']}）：[{step['title']}]({step['url']})",
                  f"- 来源：{step['source']} · 标签：{'、'.join(step['tags']) or '未分类'}",
                  f"- 目标：{step['goal']}", ""]
    return "\n".join(lines)
