"""技能词典与岗位技能抽取。

两套词典：
- TAG_KEYWORDS 在 collectors/rss_aggregator.py（条目打标，18+ 类）；
- JOB_SKILL_KEYWORDS 在这里：岗位文本 → 规范技能名，供岗位技能雷达聚合。
规范名与 SKILL_TAXONOMY 对齐，避免 React.js/ReactJS/react 碎片化计数。
"""
from __future__ import annotations

import re
from collections import Counter

from .models import SKILL_TAXONOMY

# 规范技能名 → 关键词（小写；纯英文按词边界匹配，中文按子串）
JOB_SKILL_KEYWORDS: dict[str, list[str]] = {
    "Agent": ["agent", "agents", "智能体", "langgraph", "langchain", "multi-agent", "多智能体"],
    "RAG": ["rag", "retrieval-augmented", "检索增强", "向量检索", "vector database", "向量数据库"],
    "Prompt": ["prompt engineering", "prompt", "提示词"],
    "LLM": ["llm", "llms", "大模型", "large language model", "gpt", "生成式", "generative ai"],
    "MCP": ["mcp", "model context protocol"],
    "Eval": ["evaluation", "评测", "benchmark", "langfuse", "可观测", "observability"],
    "Python": ["python", "fastapi", "django", "flask"],
    "Java": ["java", "spring boot", "spring ai", "spring", "jvm"],
    "Frontend": ["react", "vue", "typescript", "javascript", "前端", "next.js", "frontend"],
    "Backend": ["后端", "backend", "api 设计", "微服务", "microservices", "golang", "go 语言", "node.js"],
    "Data": ["sql", "postgres", "postgresql", "mysql", "redis", "数据工程", "data engineering", "etl", "spark"],
    "DevOps": ["kubernetes", "k8s", "docker", "ci/cd", "devops", "部署", "linux"],
    "Security": ["security", "安全", "oauth", "渗透", "加密"],
    "FDE": ["fde", "前沿部署", "forward deployed", "私有化部署", "客户交付", "解决方案"],
    "AI": ["ai", "人工智能", "machine learning", "机器学习", "深度学习", "deep learning"],
    "Mobile": ["android", "ios", "flutter", "移动开发"],
    "Project": ["开源", "open source", "github"],
}

# 非技能要求：语言/软性要求不是可学技能，不进技能雷达排名（Phase A 的 English 噪音来源）。
# 单独计数展示在次级列表，让用户仍能看到「岗位普遍要求英文」这类信号。
NON_SKILL_KEYWORDS: dict[str, list[str]] = {
    "English": ["english", "英语", "英文"],
    "Communication": ["communication", "沟通", "表达能力"],
    "Teamwork": ["teamwork", "team player", "团队协作", "协作能力"],
    "Leadership": ["leadership", "领导力", "带队"],
}


def _pattern(word: str) -> re.Pattern | None:
    if any(ord(ch) > 127 for ch in word):
        return None
    return re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")


_JOB_PATTERNS = {skill: [(w, _pattern(w)) for w in words]
                 for skill, words in JOB_SKILL_KEYWORDS.items()}
_NON_SKILL_PATTERNS = {name: [(w, _pattern(w)) for w in words]
                       for name, words in NON_SKILL_KEYWORDS.items()}


def _extract(text: str, patterns: dict) -> list[str]:
    low = (text or "").lower()
    if not low:
        return []
    return [name for name, pairs in patterns.items()
            if any(pat.search(low) if pat else w in low for w, pat in pairs)]


def extract_job_skills(text: str) -> list[str]:
    """从岗位标题+描述抽取规范技能名（按词典顺序返回，去重）。只含可学技能。"""
    return _extract(text, _JOB_PATTERNS)


def extract_non_skill_requirements(text: str) -> list[str]:
    """抽取非技能要求（English/沟通/协作等），与技能分开计数。"""
    return _extract(text, _NON_SKILL_PATTERNS)


JOB_REGIONS = ("all", "domestic", "overseas")
REGION_LABELS = {"all": "全部", "domestic": "国内", "overseas": "海外"}


def normalize_region(region: str | None) -> str:
    region = str(region or "all").strip().lower()
    aliases = {"": "all", "全部": "all", "cn": "domestic", "china": "domestic",
               "国内": "domestic", "intl": "overseas", "global": "overseas",
               "海外": "overseas"}
    region = aliases.get(region, region)
    return region if region in JOB_REGIONS else "all"


def region_of(item) -> str:
    """岗位地区：显式 extra.region 优先；V2EX 酷工作为国内，旧岗位源为海外。"""
    if isinstance(item, dict):
        extra = item.get("extra") or item.get("meta") or {}
        platform = str(item.get("platform") or "")
        source = str(item.get("source") or "")
        item_type = str(item.get("item_type") or "")
    else:
        extra = getattr(item, "extra", {}) or {}
        platform = str(getattr(item, "platform", "") or "")
        source = str(getattr(item, "source", "") or "")
        item_type = str(getattr(item, "item_type", "") or "")
    region = normalize_region(extra.get("region")) if extra.get("region") else ""
    if region in ("domestic", "overseas"):
        return region
    if str(extra.get("source_platform") or "") == "v2ex-jobs" or platform == "V2EX 酷工作":
        return "domestic"
    if item_type == "job" or source == "jobs":
        return "overseas"
    return ""


def filter_jobs_by_region(items, region: str = "all") -> list:
    region = normalize_region(region)
    jobs = [i for i in items
            if (i.get("item_type") if isinstance(i, dict) else getattr(i, "item_type", "")) == "job"]
    if region == "all":
        return jobs
    return [i for i in jobs if region_of(i) == region]


def _field(item, name, default=""):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def job_skill_counts(items) -> Counter:
    """统计岗位条目的技能提及数（每条岗位每技能记 1 次）。"""
    counts: Counter = Counter()
    for item in items:
        skills = list(_field(item, "job_skills", []) or [])
        if not skills and _field(item, "item_type") == "job":
            skills = extract_job_skills(
                f"{_field(item, 'title')} {_field(item, 'summary')}")
        counts.update(set(skills))
    return counts


def job_radar(items, top_n: int = 12, region: str = "all") -> list[dict]:
    """岗位技能雷达：[{skill, mentions, share}]，share 为占岗位条目比例。"""
    jobs = filter_jobs_by_region(items, region)
    total = len(jobs)
    if not total:
        return []
    counts = job_skill_counts(jobs)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    return [{"skill": skill, "mentions": n, "share": round(n / total, 3),
             "region": normalize_region(region)}
            for skill, n in ranked]


def non_skill_counts(items) -> Counter:
    """非技能要求提及数（每条岗位每项记 1 次）；优先用条目 extra 里已抽取的结果。"""
    counts: Counter = Counter()
    for item in items:
        if _field(item, "item_type") != "job":
            continue
        extra = _field(item, "extra", {}) or _field(item, "meta", {}) or {}
        reqs = list(extra.get("non_skill_requirements") or [])
        if not reqs:
            reqs = extract_non_skill_requirements(
                f"{_field(item, 'title')} {_field(item, 'summary')}")
        counts.update(set(reqs))
    return counts


def radar_non_skill(items, top_n: int = 8, region: str = "all") -> list[dict]:
    """非技能要求次级列表：[{skill, mentions, share}]，不进技能排名。"""
    jobs = filter_jobs_by_region(items, region)
    if not jobs:
        return []
    counts = non_skill_counts(jobs)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    return [{"skill": s, "mentions": n, "share": round(n / len(jobs), 3)} for s, n in ranked]


def radar_trend(items, days: int = 14, top_n: int = 12, today=None,
                region: str = "all") -> dict:
    """14 天雷达趋势：按岗位发布日期分桶计数（只用已存岗位条目，不补造）。

    返回 {days: [日期...], skills: {技能: [每日提及...]}, delta7: {技能: 近7天-前7天}}。
    无日期的岗位不进趋势（无法诚实归桶），但仍进总雷达。
    """
    from datetime import date, timedelta
    days = max(1, int(days))
    end = today or date.today()
    window = [end - timedelta(days=days - 1 - i) for i in range(days)]
    index = {d: i for i, d in enumerate(window)}
    series: dict[str, list[int]] = {}
    for item in filter_jobs_by_region(items, region):
        dt = item.published_dt() if hasattr(item, "published_dt") else None
        if dt is None:
            continue
        pos = index.get(dt.date())
        if pos is None:
            continue
        skills = list(_field(item, "job_skills", []) or []) or \
            extract_job_skills(f"{_field(item, 'title')} {_field(item, 'summary')}")
        for skill in set(skills):
            series.setdefault(skill, [0] * days)[pos] += 1
    top = sorted(series, key=lambda s: -sum(series[s]))[:max(1, int(top_n))]
    half = days // 2
    delta7 = {s: sum(series[s][half:]) - sum(series[s][:half]) for s in top}
    return {"days": [d.isoformat() for d in window],
            "skills": {s: series[s] for s in top}, "delta7": delta7}


def skill_gap(items, my_skills, top_n: int = 5, region: str = "all") -> list[dict]:
    """我的技能差距：雷达 Top 技能里不在 my_skills 的，按占比降序。

    my_skills 为空时返回 []（没声明掌握什么，就不假装算得出差距）。
    """
    mine = {str(s) for s in (my_skills or [])}
    if not mine:
        return []
    radar = job_radar(items, top_n=50, region=region)
    trend = radar_trend(items, top_n=50, region=region)
    gaps = []
    for row in radar:
        if row["skill"] in mine:
            continue
        gaps.append({**row, "trend": trend["skills"].get(row["skill"], []),
                     "delta7": trend["delta7"].get(row["skill"])})
        if len(gaps) >= max(1, int(top_n)):
            break
    return gaps


def enriched_radar(items, my_skills=None, top_n: int = 12, days: int = 14,
                   region: str = "all") -> list[dict]:
    """雷达行富集：每行带 14 天 trend、delta7 与 gap 标记（站点/仪表盘/CLI 共用）。

    all 视图额外带国内/海外拆分，供路线热度与站点切换共用。
    """
    region = normalize_region(region)
    mine = {str(s) for s in (my_skills or [])}
    trend = radar_trend(items, days=days, top_n=50, region=region)
    domestic = {r["skill"]: r for r in job_radar(items, top_n=50, region="domestic")}
    overseas = {r["skill"]: r for r in job_radar(items, top_n=50, region="overseas")}
    rows = []
    for row in job_radar(items, top_n=top_n, region=region):
        skill = row["skill"]
        rows.append({**row,
                     "trend": trend["skills"].get(skill, []),
                     "delta7": trend["delta7"].get(skill),
                     "gap": bool(mine) and skill not in mine,
                     "domestic_mentions": domestic.get(skill, {}).get("mentions", 0),
                     "domestic_share": domestic.get(skill, {}).get("share", 0),
                     "overseas_mentions": overseas.get(skill, {}).get("mentions", 0),
                     "overseas_share": overseas.get(skill, {}).get("share", 0)})
    return rows


def radar_regions(items, my_skills=None, top_n: int = 12) -> dict:
    """全部/国内/海外三套雷达（站点切换与 CLI 共用）。"""
    out = {}
    for region in JOB_REGIONS:
        jobs = filter_jobs_by_region(items, region)
        out[region] = {
            "region": region,
            "label": REGION_LABELS[region],
            "total": len(jobs),
            "rows": enriched_radar(items, my_skills=my_skills, top_n=top_n, region=region),
            "skill_gap": skill_gap(items, my_skills, region=region),
            "non_skill": radar_non_skill(items, region=region),
        }
    return out


def derive_skills(tags: list[str], job_skills: list[str] | None = None) -> list[str]:
    skills = [t for t in tags if t in SKILL_TAXONOMY]
    for skill in job_skills or []:
        if skill not in skills:
            skills.append(skill)
    return skills
