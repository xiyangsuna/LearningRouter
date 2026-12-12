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
    "English": ["english", "英语", "英文"],
}


def _pattern(word: str) -> re.Pattern | None:
    if any(ord(ch) > 127 for ch in word):
        return None
    return re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")


_JOB_PATTERNS = {skill: [(w, _pattern(w)) for w in words]
                 for skill, words in JOB_SKILL_KEYWORDS.items()}


def extract_job_skills(text: str) -> list[str]:
    """从岗位标题+描述抽取规范技能名（按词典顺序返回，去重）。"""
    low = (text or "").lower()
    if not low:
        return []
    return [skill for skill, pairs in _JOB_PATTERNS.items()
            if any(pat.search(low) if pat else w in low for w, pat in pairs)]


def job_skill_counts(items) -> Counter:
    """统计岗位条目的技能提及数（每条岗位每技能记 1 次）。"""
    counts: Counter = Counter()
    for item in items:
        skills = list(getattr(item, "job_skills", []) or [])
        if not skills and getattr(item, "item_type", "") == "job":
            skills = extract_job_skills(f"{item.title} {item.summary}")
        counts.update(set(skills))
    return counts


def job_radar(items, top_n: int = 12) -> list[dict]:
    """岗位技能雷达：[{skill, mentions, share}]，share 为占岗位条目比例。"""
    jobs = [i for i in items if getattr(i, "item_type", "") == "job"]
    total = len(jobs)
    if not total:
        return []
    counts = job_skill_counts(jobs)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    return [{"skill": skill, "mentions": n, "share": round(n / total, 3)}
            for skill, n in ranked]


def derive_skills(tags: list[str], job_skills: list[str] | None = None) -> list[str]:
    skills = [t for t in tags if t in SKILL_TAXONOMY]
    for skill in job_skills or []:
        if skill not in skills:
            skills.append(skill)
    return skills
