"""外部课程目录采集器：MS Learn API + Sitemap/目录增量发现 + 人工种子。

分级接入（实测结论）：
- Microsoft Learn：learn.microsoft.com/api/catalog/ 公开 JSON，API 直连；
- DeepLearning.AI：官方 sitemap.xml（robots 允许，含 /courses/ 与
  /specializations/ 共 130+ 课），按 lastmod 增量发现新课；
- Google Skills：sitemap 只有入口页，目录页内嵌 JSON（pagedSearchResults），
  以 keywords 参数按主题增量发现（实测 generative ai 等关键词有效）；
- AWS Skill Builder / Coursera / edX：无可用公开目录 API（Coursera 405、
  edX 401 实测），走人工种子目录，只存标题/链接/技能映射，不爬目录。
种子条目 extra.curated=True；所有课程带 liveness 字段（存活状态由
liveness 模块检查写入，采集本身不假装查过）。
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import urllib.parse
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem, safe_float
from .rss_aggregator import dedup_items, tag_item

MSLEARN_API = "https://learn.microsoft.com/api/catalog/"
DLAI_SITEMAP = "https://www.deeplearning.ai/sitemap.xml"
GOOGLE_CATALOG = "https://www.skills.google/catalog"
GOOGLE_KEYWORDS = ("generative ai", "machine learning", "ai agents", "prompt engineering")

_AI_HINTS = ("ai", "machine learning", "generative", "openai", "cognitive",
             "prompt", "agent", "llm", "azure-ai", "azure-openai",
             "artificial-intelligence", "data-science", "mlflow", "foundry")

# 人工种子：平台 / 标题 / 链接 / 免费 / 技能（技能名与打标词典对齐）
COURSE_SEEDS: list[dict] = [
    {"platform": "DeepLearning.AI", "title": "ChatGPT Prompt Engineering for Developers",
     "url": "https://www.deeplearning.ai/short-courses/chatgpt-prompt-engineering-for-developers/",
     "free": True, "skills": ["Prompt", "LLM", "AI"]},
    {"platform": "DeepLearning.AI", "title": "LangChain for LLM Application Development",
     "url": "https://www.deeplearning.ai/short-courses/langchain-for-llm-application-development/",
     "free": True, "skills": ["Agent", "RAG", "Python"]},
    {"platform": "DeepLearning.AI", "title": "Building Systems with the ChatGPT API",
     "url": "https://www.deeplearning.ai/short-courses/building-systems-with-chatgpt/",
     "free": True, "skills": ["LLM", "Backend", "Eval"], "primary": "LLM"},
    {"platform": "DeepLearning.AI", "title": "AI Agents in LangGraph",
     "url": "https://www.deeplearning.ai/short-courses/ai-agents-in-langgraph/",
     "free": True, "skills": ["Agent", "Python"]},
    {"platform": "DeepLearning.AI", "title": "Functions, Tools and Agents with LangChain",
     "url": "https://www.deeplearning.ai/short-courses/functions-tools-agents-langchain/",
     "free": True, "skills": ["Agent", "MCP", "Python"], "primary": "Agent"},
    {"platform": "DeepLearning.AI", "title": "Generative AI with Large Language Models",
     "url": "https://www.coursera.org/learn/generative-ai-with-llms",
     "free": False, "skills": ["LLM", "AI"]},
    {"platform": "DeepLearning.AI", "title": "Machine Learning Specialization（吴恩达）",
     "url": "https://www.coursera.org/specializations/machine-learning-introduction",
     "free": False, "skills": ["AI", "Math", "Python"]},
    {"platform": "Google Skills", "title": "Introduction to Generative AI",
     "url": "https://www.skills.google/course_templates/536",
     "free": True, "skills": ["LLM", "AI"]},
    {"platform": "Google Skills", "title": "Prompt Design in Vertex AI",
     "url": "https://www.skills.google/course_templates/976",
     "free": True, "skills": ["Prompt", "LLM"]},
    {"platform": "AWS Skill Builder", "title": "Amazon Bedrock Getting Started",
     "url": "https://skillbuilder.aws/learn/6K4M2A3F9E/amazon-bedrock-getting-started",
     "free": True, "skills": ["LLM"], "primary": "LLM"},
    {"platform": "AWS Skill Builder", "title": "Generative AI Essentials on AWS",
     "url": "https://aws.amazon.com/training/learn-about/generative-ai/",
     "free": True, "skills": ["LLM", "AI", "Eval"]},
    {"platform": "Coursera", "title": "Generative AI for Everyone（Andrew Ng）",
     "url": "https://www.coursera.org/learn/generative-ai-for-everyone",
     "free": False, "skills": ["AI", "Career"]},
    {"platform": "Coursera", "title": "Prompt Engineering Specialization（Vanderbilt）",
     "url": "https://www.coursera.org/specializations/prompt-engineering",
     "free": False, "skills": ["Prompt", "LLM"]},
    {"platform": "edX", "title": "CS50's Introduction to Artificial Intelligence with Python（Harvard）",
     "url": "https://www.edx.org/learn/artificial-intelligence/harvard-university-cs50-s-introduction-to-artificial-intelligence-with-python",
     "free": True, "skills": ["AI", "Python", "Math"]},
    {"platform": "Microsoft Learn", "title": "Azure AI 应用与 Agent 入门路径（种子入口）",
     "url": "https://learn.microsoft.com/en-us/training/paths/get-started-ai-apps-agents/",
     "free": True, "skills": ["LLM", "Backend", "Eval"]},
    # 备考课程池（证书↔课程映射的引用目标，URL 均经存活实测）
    {"platform": "Microsoft Learn", "title": "Azure AI 基础学习路径（AI-901 备考）",
     "url": "https://learn.microsoft.com/en-us/training/paths/get-started-with-artificial-intelligence-on-azure/",
     "free": True, "skills": ["AI", "LLM"]},
    {"platform": "Microsoft Learn", "title": "在 Azure 上开发 AI 智能体学习路径（AI-103 备考）",
     "url": "https://learn.microsoft.com/en-us/training/paths/develop-ai-agents-on-azure/",
     "free": True, "skills": ["Agent", "RAG", "MCP"]},
    {"platform": "AWS Skill Builder", "title": "AWS 机器学习与 AI 学习入口（AIF-C01 备考）",
     "url": "https://aws.amazon.com/training/learn-about/machine-learning/",
     "free": True, "skills": ["AI", "Eval", "Data"]},
    {"platform": "Google Skills", "title": "Introduction to Large Language Models",
     "url": "https://www.skills.google/course_templates/539",
     "free": True, "skills": ["LLM", "AI"]},
    {"platform": "Kubernetes", "title": "Kubernetes 官方教程（CKA/CKAD 备考）",
     "url": "https://kubernetes.io/docs/tutorials/",
     "free": True, "skills": ["DevOps", "Backend"], "primary": "DevOps"},
    {"platform": "Databricks", "title": "Databricks Academy 培训入口",
     "url": "https://www.databricks.com/learn/training",
     "free": True, "skills": ["AI", "Data"]},
    {"platform": "Oracle", "title": "Oracle Java 官方教程（OCP 备考）",
     "url": "https://docs.oracle.com/javase/tutorial/",
     "free": True, "skills": ["Java", "Backend"], "primary": "Java"},
    {"platform": "腾讯云", "title": "腾讯云教育培训入口（FDE/TCCA 备考）",
     "url": "https://cloud.tencent.com/edu",
     "free": True, "skills": ["AI", "FDE"], "primary": "FDE"},
    {"platform": "阿里云", "title": "阿里云大学培训入口（ACP 备考）",
     "url": "https://edu.aliyun.com/",
     "free": True, "skills": ["AI", "Java"]},
    {"platform": "GitHub", "title": "GitHub Skills 官方练习（GH-900 备考）",
     "url": "https://skills.github.com/",
     "free": True, "skills": ["Project", "DevOps"]},
    # v1.5 补齐路线技能的存活主课程（URL 来自官方 sitemap / MS Learn 目录实测）
    {"platform": "DeepLearning.AI", "title": "MCP: Build Rich-Context AI Apps with Anthropic",
     "url": "https://www.deeplearning.ai/courses/mcp-build-rich-context-ai-apps-with-anthropic",
     "free": True, "skills": ["MCP", "Agent"], "primary": "MCP"},
    {"platform": "DeepLearning.AI", "title": "Evaluating AI Agents",
     "url": "https://www.deeplearning.ai/courses/evaluating-ai-agents",
     "free": True, "skills": ["Eval", "Agent"], "primary": "Eval"},
    {"platform": "DeepLearning.AI", "title": "Mathematics for Machine Learning and Data Science",
     "url": "https://www.deeplearning.ai/specializations/mathematics-for-machine-learning-and-data-science",
     "free": False, "skills": ["Math", "AI", "Data"], "primary": "Math"},
    {"platform": "Microsoft Learn", "title": "Describe security and compliance concepts",
     "url": "https://learn.microsoft.com/en-us/training/modules/describe-security-concepts-methodologies/",
     "free": True, "skills": ["Security"], "primary": "Security"},
    {"platform": "Microsoft Learn", "title": "Build your first HTML webpage",
     "url": "https://learn.microsoft.com/en-us/training/modules/build-first-html-webpage/",
     "free": True, "skills": ["Frontend"], "primary": "Frontend"},
    {"platform": "Android Developers", "title": "Android Basics with Compose",
     "url": "https://developer.android.com/courses/android-basics-compose/course",
     "free": True, "skills": ["Mobile", "Frontend"], "primary": "Mobile"},
    {"platform": "Microsoft Learn", "title": "Build serverless AI backends with Azure Functions",
     "url": "https://learn.microsoft.com/en-us/training/modules/build-backends-azure-functions/",
     "free": True, "skills": ["Backend", "LLM"], "primary": "Backend"},
    {"platform": "DeepLearning.AI", "title": "Data Engineering Specialization",
     "url": "https://www.deeplearning.ai/specializations/data-engineering",
     "free": False, "skills": ["Data", "Backend"], "primary": "Data"},
    {"platform": "DeepLearning.AI", "title": "LangChain: Chat with Your Data",
     "url": "https://www.deeplearning.ai/courses/langchain-chat-with-your-data",
     "free": True, "skills": ["RAG", "Python"], "primary": "RAG"},
    {"platform": "DeepLearning.AI", "title": "AI Python for Beginners",
     "url": "https://www.deeplearning.ai/courses/ai-python-for-beginners",
     "free": True, "skills": ["Python", "AI"], "primary": "Python"},
    # v1.6 薄弱技能补齐（URL 均经 2026-12-13 联网实测 HTTP 200）
    {"platform": "Python.org", "title": "The Python Tutorial（官方教程）",
     "url": "https://docs.python.org/3/tutorial/",
     "free": True, "skills": ["Python"], "primary": "Python"},
    {"platform": "Harvard CS50", "title": "CS50's Introduction to Programming with Python",
     "url": "https://cs50.harvard.edu/python/",
     "free": True, "skills": ["Python"], "primary": "Python"},
    {"platform": "MDN", "title": "Learn Web Development（MDN 前端学习路径）",
     "url": "https://developer.mozilla.org/en-US/docs/Learn_web_development",
     "free": True, "skills": ["Frontend"], "primary": "Frontend"},
    {"platform": "freeCodeCamp", "title": "JavaScript Algorithms and Data Structures",
     "url": "https://www.freecodecamp.org/learn/javascript-algorithms-and-data-structures-v8/",
     "free": True, "skills": ["Frontend", "Math"], "primary": "Frontend"},
    {"platform": "Flutter", "title": "Learn Flutter（官方入门路径）",
     "url": "https://docs.flutter.dev/get-started/learn-flutter",
     "free": True, "skills": ["Mobile", "Frontend"], "primary": "Mobile"},
    {"platform": "MIT OCW", "title": "Linear Algebra（Gilbert Strang, MIT 18.06）",
     "url": "https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/",
     "free": True, "skills": ["Math"], "primary": "Math"},
    {"platform": "Khan Academy", "title": "Linear Algebra（可汗学院）",
     "url": "https://www.khanacademy.org/math/linear-algebra",
     "free": True, "skills": ["Math"], "primary": "Math"},
    # FDE：MS Learn 全目录实测无 forward-deployed 课程；Palantir Foundry
    # 官方入门文档是 FDE 岗位的实际工作平台，作 FDE 主课程入口（明确标注）。
    {"platform": "Palantir", "title": "Palantir Foundry Getting Started（FDE 工作平台入门）",
     "url": "https://www.palantir.com/docs/foundry/getting-started/overview/",
     "free": True, "skills": ["FDE", "Data"], "primary": "FDE"},
]

SAMPLE_MSLEARN = {"modules": [{
    "title": "Experiment with Azure Machine Learning",
    "summary": "Choose this module if you want to compare models by using automated machine learning, MLflow, and the Responsible AI dashboard.",
    "levels": ["beginner"], "roles": ["data-scientist"],
    "products": ["azure-machine-learning"], "subjects": ["machine-learning"],
    "uid": "learn.wwl.experiment-azure-machine-learning", "type": "module",
    "duration_in_minutes": 66, "popularity": 0.9,
    "url": "https://learn.microsoft.com/en-us/training/modules/experiment-azure-machine-learning/?WT.mc_id=api_CatalogApi",
    "last_modified": "2026-12-01T00:00:00Z",
}]}


def _clean_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url or "")
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parsed.query)
             if not k.lower().startswith("wt.mc_id")]
    return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(query)))


def is_ai_course(module: dict) -> bool:
    text = " ".join([str(module.get("title", "")), str(module.get("summary", "")),
                     " ".join(module.get("products") or []),
                     " ".join(module.get("subjects") or []),
                     " ".join(module.get("roles") or [])]).lower()
    return any(h in text for h in _AI_HINTS)


ROUTE_COURSE_SKILLS = ("AI", "LLM", "Agent", "MCP", "RAG", "Prompt", "Eval",
                       "Python", "Java", "Frontend", "Backend", "Data", "DevOps",
                       "Security", "FDE", "Mobile", "Math")
# 主技能证据词：标题命中权重最高；纯英文按词边界，避免 JavaScript 误判 Java。
COURSE_SKILL_EVIDENCE: dict[str, tuple[str, ...]] = {
    "AI": ("artificial intelligence", "generative ai", "machine learning", "ai", "copilot", "人工智能", "机器学习"),
    "LLM": ("large language model", "language model", "llm", "llms", "chatgpt", "gpt", "bedrock", "大模型"),
    "Agent": ("agent", "agents", "agentic", "langgraph", "智能体"),
    "MCP": ("model context protocol", "mcp"),
    "RAG": ("rag", "retrieval", "vector database", "vector databases", "embeddings", "chat with your data", "检索增强"),
    "Prompt": ("prompt", "prompting", "提示词"),
    "Eval": ("evaluating", "evaluation", "evaluate", "eval", "debugging generative", "quality", "observability", "opentelemetry", "measure and mitigate", "评测"),
    "Python": ("python",),
    "Java": ("java", "spring", "jvm"),
    "Frontend": ("frontend", "html", "css", "javascript", "typescript", "web development", "webpage", "react", "vue", "angular", "前端"),
    "Backend": ("backend", "backends", "web api", "api", "apis", "asp.net", "microservices", "serverless", "后端"),
    "Data": ("data engineering", "data analytics", "database", "databases", "sql", "postgresql", "postgres", "mysql", "数据"),
    "DevOps": ("devops", "kubernetes", "k8s", "docker", "ci/cd", "github actions", "continuous deployment", "deployment"),
    "Security": ("security", "cybersecurity", "secure", "zero trust", "identity", "defender", "sentinel", "oauth", "安全"),
    "FDE": ("fde", "forward deployed", "前沿部署", "客户交付"),
    "Mobile": ("mobile", "android", "ios", "maui", "xamarin", "kotlin", "swift", "移动"),
    "Math": ("mathematics", "math", "statistics", "linear algebra", "probability", "数学"),
}


def _evidence_hits(text: str, terms: tuple[str, ...]) -> list[str]:
    low = (text or "").lower()
    hits = []
    for term in terms:
        if all(ord(ch) < 128 for ch in term):
            if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", low):
                hits.append(term)
        elif term in low:
            hits.append(term)
    return hits


def course_primary_skill(title: str, summary: str = "", meta_text: str = "",
                         seed_skills: list | None = None,
                         explicit: str = "") -> tuple[str, list[str], str, dict]:
    """证据化主技能：标题×3 + 元数据×2 + 摘要×1；显式种子主技能为强证据。

    平局时先看标题证据出现位置（越靠前越像主技能），再让具体技能胜过
    AI/LLM 这类伞形技能；摘要里的平台名 DeepLearning.AI 不算 AI 证据。
    """
    scores: dict[str, int] = {}
    evidence: dict[str, list[str]] = {}
    title_pos: dict[str, int] = {}
    clean_summary = re.sub(r"deeplearning\.ai", "deeplearning",
                           summary or "", flags=re.I)
    low_title = (title or "").lower()
    for skill in ROUTE_COURSE_SKILLS:
        terms = COURSE_SKILL_EVIDENCE[skill]
        title_hits = _evidence_hits(title, terms)
        meta_hits = _evidence_hits(meta_text, terms)
        summary_hits = _evidence_hits(clean_summary, terms)
        positions = [low_title.find(h) for h in title_hits if low_title.find(h) >= 0]
        title_pos[skill] = min(positions) if positions else 999
        score = len(title_hits) * 3 + len(meta_hits) * 2 + len(summary_hits)
        ev = [f"title:{h}" for h in title_hits] + [f"meta:{h}" for h in meta_hits] \
            + [f"summary:{h}" for h in summary_hits]
        if skill in (seed_skills or []):
            score += 1
            ev.append("seed_skill")
        if explicit == skill:
            score += 6
            ev.append("seed_primary")
        if score:
            scores[skill] = score
            evidence[skill] = ev
    if not scores:
        return "", [], "none", {}
    # v1.6 严格化：Security/Backend/Data 这类容易被摘要蹭词命中的技能，
    # 必须有标题证据（或显式种子主技能）才有资格当主技能；只有摘要/元数据
    # 证据时降为候选（保留分数供参考，但不当主技能）。回归案例：
    # 「Get ready to work with Microsoft Copilot」曾因摘要含 security 被标
    # Security 主技能；「Amazon Bedrock Getting Started」曾因种子摘要蹭词
    # 被标 Backend。
    TITLE_REQUIRED_SKILLS = {"Security", "Backend", "Data"}
    eligible = {s: sc for s, sc in scores.items()
                if s not in TITLE_REQUIRED_SKILLS
                or title_pos.get(s, 999) < 999 or explicit == s}
    if not eligible:
        return "", [], "none", scores
    generic = {"AI": 2, "LLM": 1}
    primary = sorted(eligible, key=lambda s: (-eligible[s], title_pos.get(s, 999),
                                               generic.get(s, 0),
                                               ROUTE_COURSE_SKILLS.index(s)))[0]
    confidence = "high" if eligible[primary] >= 6 else ("medium" if eligible[primary] >= 3 else "low")
    return primary, evidence.get(primary, []), confidence, scores


def assign_course_primary_skill(item: LearningItem) -> LearningItem:
    """给课程写 extra.primary_skill/evidence/confidence，并把主技能排到 skills 首位。"""
    if item.item_type != "course":
        return item
    extra = item.extra or {}
    meta = " ".join([str(extra.get(k) or "") if not isinstance(extra.get(k), list)
                     else " ".join(str(x) for x in extra.get(k) or [])
                     for k in ("products", "subjects", "roles", "uid", "discovery")])
    primary, evidence, confidence, scores = course_primary_skill(
        item.title, item.summary, meta, seed_skills=extra.get("seed_skills") or [],
        explicit=str(extra.get("seed_primary") or ""))
    item.extra.update({"primary_skill": primary,
                       "primary_skill_evidence": evidence,
                       "skill_confidence": confidence,
                       "skill_scores": scores})
    if primary:
        rest = [s for s in item.skills if s != primary]
        item.skills = [primary, *rest]
        if primary not in item.tags:
            item.tags = sorted(set(item.tags) | {primary})
    return item


def primary_skill_of(obj) -> str:
    """从 LearningItem / dict / view 取课程主技能；旧数据缺字段时现场按证据重算。"""
    if isinstance(obj, dict):
        extra = obj.get("extra") or {}
        title = str(obj.get("title") or "")
        summary = str(obj.get("summary") or "")
        item_type = str(obj.get("item_type") or "")
        skills = obj.get("skills") or []
    else:
        extra = getattr(obj, "extra", {}) or {}
        title = str(getattr(obj, "title", "") or "")
        summary = str(getattr(obj, "summary", "") or "")
        item_type = str(getattr(obj, "item_type", "") or "")
        skills = getattr(obj, "skills", []) or []
    primary = str(extra.get("primary_skill") or "")
    if primary in ROUTE_COURSE_SKILLS:
        return primary
    if item_type != "course":
        return ""
    meta = " ".join([str(extra.get(k) or "") if not isinstance(extra.get(k), list)
                     else " ".join(str(x) for x in extra.get(k) or [])
                     for k in ("products", "subjects", "roles", "uid", "discovery")])
    primary, _, _, _ = course_primary_skill(
        title, summary, meta, seed_skills=extra.get("seed_skills") or skills,
        explicit=str(extra.get("seed_primary") or ""))
    return primary


def course_skill_coverage(items) -> dict:
    """每路线技能的存活主课程覆盖：{skill: {alive,total,examples}}。"""
    out = {s: {"alive": 0, "total": 0, "examples": []} for s in ROUTE_COURSE_SKILLS}
    for item in items or []:
        item_type = item.get("item_type") if isinstance(item, dict) else getattr(item, "item_type", "")
        if item_type != "course":
            continue
        primary = primary_skill_of(item)
        if primary not in out:
            continue
        extra = item.get("extra") if isinstance(item, dict) else getattr(item, "extra", {})
        title = item.get("title") if isinstance(item, dict) else getattr(item, "title", "")
        out[primary]["total"] += 1
        if (extra or {}).get("liveness_status") == "alive":
            out[primary]["alive"] += 1
            if len(out[primary]["examples"]) < 3:
                out[primary]["examples"].append(str(title))
    return out


def _mslearn_item(m: dict, targeted_skill: str = "") -> LearningItem:
    minutes = int(safe_float(m.get("duration_in_minutes")))
    item = LearningItem(
        title=m.get("title") or "", url=_clean_url(m.get("url") or ""),
        source="courses", source_type="course", platform="Microsoft Learn",
        summary=(m.get("summary") or "")[:400],
        tags=["Course"], published_at=m.get("last_modified") or "",
        heat=safe_float(m.get("popularity")) * 100,
        extra={"free": True, "curated": False, "uid": m.get("uid") or "",
               "duration_minutes": minutes,
               "levels": m.get("levels") or [], "roles": m.get("roles") or [],
               "products": m.get("products") or [],
               "subjects": m.get("subjects") or [],
               "discovery": "targeted" if targeted_skill else "catalog",
               "targeted_skill": targeted_skill,
               "liveness_status": "unknown", "liveness_checked_at": ""})
    item = assign_course_primary_skill(tag_item(item))
    levels = [str(x).lower() for x in (m.get("levels") or [])]
    if "beginner" in levels:
        item.difficulty = "入门"
    elif "advanced" in levels:
        item.difficulty = "高级"
    elif levels:
        item.difficulty = "中级"
    return item


def parse_mslearn_catalog(data: dict, limit: int = 20) -> list[LearningItem]:
    modules = [m for m in (data.get("modules") or []) if isinstance(m, dict) and is_ai_course(m)]
    modules.sort(key=lambda m: safe_float(m.get("popularity")), reverse=True)
    items = [_mslearn_item(m) for m in modules[:max(1, int(limit))]]
    return [i for i in items if i.title and i.url]


def parse_mslearn_targeted(data: dict, limit_per_skill: int = 2) -> list[LearningItem]:
    """按路线技能关键词在 MS Learn 全目录定向找课：只收主技能证据命中的模块。"""
    modules = [m for m in (data.get("modules") or []) if isinstance(m, dict)]
    out: list[LearningItem] = []
    seen: set[str] = set()
    for skill in ROUTE_COURSE_SKILLS:
        scored = []
        for m in modules:
            meta = " ".join([" ".join(m.get("products") or []),
                             " ".join(m.get("subjects") or []),
                             " ".join(m.get("roles") or []), str(m.get("uid") or "")])
            primary, _, _, scores = course_primary_skill(
                str(m.get("title") or ""), str(m.get("summary") or ""), meta)
            if primary != skill or scores.get(skill, 0) < 3:
                continue
            scored.append((scores[skill], safe_float(m.get("popularity")), m))
        scored.sort(key=lambda x: (-x[0], -x[1], str(x[2].get("title") or "")))
        for _, _, m in scored[:max(1, int(limit_per_skill))]:
            item = _mslearn_item(m, targeted_skill=skill)
            if item.url and item.url not in seen:
                seen.add(item.url)
                out.append(item)
    return out


def seed_items() -> list[LearningItem]:
    items = []
    for seed in COURSE_SEEDS:
        item = LearningItem(
            title=seed["title"], url=seed["url"], source="courses",
            source_type="course", platform=seed["platform"],
            summary=f"{seed['platform']} 课程（人工精选种子）：技能 {'、'.join(seed['skills'])}；"
                    f"{'免费' if seed['free'] else '付费/可旁听'}，以平台页面为准。",
            tags=["Course", *seed["skills"]],
            extra={"free": bool(seed["free"]), "curated": True,
                   "seed_skills": list(seed["skills"]),
                   "seed_primary": str(seed.get("primary") or ""),
                   "liveness_status": "unknown", "liveness_checked_at": ""})
        items.append(assign_course_primary_skill(tag_item(item)))
    return items


# ---------- Sitemap / 目录增量发现（Phase B） ----------

_ACRONYMS = {"ai": "AI", "llm": "LLM", "llms": "LLMs", "rag": "RAG", "mcp": "MCP",
             "api": "API", "apis": "APIs", "gpt": "GPT", "ml": "ML", "nlp": "NLP", "cv": "CV",
             "sql": "SQL", "aws": "AWS", "gcp": "GCP", "sdk": "SDK", "ui": "UI",
             "langgraph": "LangGraph", "langchain": "LangChain", "chatgpt": "ChatGPT"}
_SMALL_WORDS = {"in", "for", "with", "and", "of", "the", "to", "a", "an", "on", "by"}


def humanize_slug(slug: str) -> str:
    """把 URL slug 还原成可读标题：ai-agents-in-langgraph → AI Agents in LangGraph。"""
    words = [w for w in re.split(r"[-_]+", slug or "") if w]
    out = []
    for i, w in enumerate(words):
        low = w.lower()
        if low in _ACRONYMS:
            out.append(_ACRONYMS[low])
        elif i > 0 and low in _SMALL_WORDS:
            out.append(low)
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def parse_sitemap_courses(xml_text: str, platform: str = "DeepLearning.AI",
                          path_markers: tuple = ("/courses/", "/specializations/"),
                          limit: int = 35) -> list[LearningItem]:
    """解析 sitemap.xml 里的课程 URL（按 lastmod 新→旧取 limit 条）。"""
    entries = []
    for block in re.findall(r"<url>(.*?)</url>", xml_text or "", re.S):
        loc = re.search(r"<loc>([^<]+)</loc>", block)
        if not loc:
            continue
        url = loc.group(1).strip()
        path = urllib.parse.urlparse(url).path
        if not any(marker in path for marker in path_markers):
            continue
        slug = path.rstrip("/").rsplit("/", 1)[-1]
        if not slug or slug in ("courses", "specializations"):
            continue
        lastmod = re.search(r"<lastmod>([^<]+)</lastmod>", block)
        entries.append((url, slug, lastmod.group(1).strip() if lastmod else ""))
    entries.sort(key=lambda e: e[2], reverse=True)
    items = []
    for url, slug, lastmod in entries[:max(1, int(limit))]:
        title = humanize_slug(slug)
        is_spec = "/specializations/" in url
        item = LearningItem(
            title=title, url=url, source="courses", source_type="course",
            platform=platform,
            summary=f"{platform} {'专项课程' if is_spec else '短课程'}（Sitemap 增量发现）："
                    f"{title}。以平台页面为准。",
            tags=["Course"], published_at=lastmod,
            extra={"free": not is_spec, "curated": False, "discovery": "sitemap",
                   "liveness_status": "unknown", "liveness_checked_at": ""})
        items.append(assign_course_primary_skill(tag_item(item)))
    return [i for i in items if i.title and i.url]


def parse_sitemap_targeted(xml_text: str, limit_per_skill: int = 2) -> list[LearningItem]:
    """从 DLAI sitemap 全量标题里按主技能定向挑课（MCP/Eval/Math 等缺口优先）。"""
    all_items = parse_sitemap_courses(xml_text, limit=1000)
    out: list[LearningItem] = []
    seen: set[str] = set()
    for skill in ROUTE_COURSE_SKILLS:
        candidates = [i for i in all_items if primary_skill_of(i) == skill]
        candidates.sort(key=lambda i: i.published_at or "", reverse=True)
        candidates.sort(key=lambda i: -(i.extra.get("skill_scores") or {}).get(skill, 0))
        for item in candidates[:max(1, int(limit_per_skill))]:
            if item.url not in seen:
                item.extra["discovery"] = "sitemap-targeted"
                item.extra["targeted_skill"] = skill
                seen.add(item.url)
                out.append(item)
    return out


def _parse_duration_minutes(text: str) -> int:
    text = (text or "").lower()
    total = 0
    hours = re.search(r"(\d+(?:\.\d+)?)\s*hour", text)
    minutes = re.search(r"(\d+)\s*minute", text)
    if hours:
        total += int(float(hours.group(1)) * 60)
    if minutes:
        total += int(minutes.group(1))
    return total


_GOOGLE_LEVELS = {"introductory": "入门", "beginner": "入门",
                  "intermediate": "中级", "advanced": "高级"}


GOOGLE_TARGETED_KEYWORDS = {
    "Security": ("cybersecurity", "security"),
    "MCP": ("model context protocol", "mcp"),
    "Eval": ("evaluation", "responsible ai"),
    "Frontend": ("frontend", "web development"),
    "Mobile": ("android development", "mobile development"),
    "Math": ("mathematics", "statistics"),
    "Data": ("data analytics", "data engineering"),
    "Python": ("python programming", "python"),
    "FDE": ("forward deployed", "solutions engineering"),
}


def parse_google_catalog(html_text: str, limit: int = 15,
                         target_skill: str = "") -> list[LearningItem]:
    """解析 Google Skills 目录页内嵌 JSON（pagedSearchResults）。

    target_skill 非空时走定向模式：非 AI 课程只要主技能证据命中目标技能也收。
    """
    text = html_lib.unescape(html_text or "")
    match = re.search(r"pagedSearchResults='(\{.*?\})'", text, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []
    items = []
    seen: set[str] = set()
    for row in data.get("searchResults") or []:
        if not isinstance(row, dict):
            continue
        path = str(row.get("path") or "")
        title = str(row.get("title") or "").strip()
        if not title or "/course_templates/" not in path:
            continue
        url = "https://www.skills.google" + path.split("?")[0]
        if url in seen:
            continue
        seen.add(url)
        desc = re.sub(r"\s+", " ", str(row.get("description") or "")).strip()
        if target_skill:
            primary, _, _, scores = course_primary_skill(title, desc)
            if primary != target_skill or scores.get(target_skill, 0) < 3:
                continue
        elif not is_ai_course({"title": title, "summary": desc, "products": [],
                               "subjects": [], "roles": []}):
            continue
        item = LearningItem(
            title=title, url=url, source="courses", source_type="course",
            platform="Google Skills", summary=desc[:400] or f"Google Skills 课程：{title}。",
            tags=["Course"],
            extra={"free": True, "curated": False,
                   "discovery": "catalog-targeted" if target_skill else "catalog",
                   "targeted_skill": target_skill,
                   "duration_minutes": _parse_duration_minutes(str(row.get("duration") or "")),
                   "credential_type": row.get("credentialType") or "",
                   "liveness_status": "unknown", "liveness_checked_at": ""})
        item = assign_course_primary_skill(tag_item(item))
        item.difficulty = _GOOGLE_LEVELS.get(str(row.get("level") or "").lower(), "中级")
        items.append(item)
        if len(items) >= max(1, int(limit)):
            break
    return items


SAMPLE_SITEMAP = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.deeplearning.ai/courses/ai-agents-in-langgraph</loc><lastmod>2026-12-10</lastmod></url>
<url><loc>https://www.deeplearning.ai/courses/evaluating-and-improving-agentic-applications</loc><lastmod>2026-12-08</lastmod></url>
<url><loc>https://www.deeplearning.ai/the-batch/issue-1</loc><lastmod>2026-12-11</lastmod></url>
</urlset>"""

SAMPLE_GOOGLE_CATALOG = """<ql-search-result-container pagedSearchResults='{"searchResults":[
{"type":"course","title":"Introduction to Generative AI","description":"Learn the fundamentals of generative AI and large language models.","path":"/course_templates/536?catalog_rank=x","duration":"45 minutes","level":"introductory","credentialType":"course"},
{"type":"course","title":"Manage Kubernetes in Google Cloud","description":"Deployments with kubectl.","path":"/course_templates/783","duration":"30 minutes","level":"intermediate","credentialType":"skill_badge"}
]}'></ql-search-result-container>"""


def fetch_dlai_sitemap(limit: int = 35, timeout: int = 20) -> list[LearningItem]:
    body = fetch_bytes(DLAI_SITEMAP, timeout=timeout, max_bytes=8 * 1024 * 1024,
                       headers={"User-Agent": "LearningRouter/1.2"})
    text = body.decode("utf-8", "ignore")
    return dedup_items(parse_sitemap_courses(text, limit=limit)
                       + parse_sitemap_targeted(text, limit_per_skill=2))


def fetch_google_skills(limit: int = 15, timeout: int = 20) -> list[LearningItem]:
    """按主题关键词逐个查 Google Skills 目录，合并去重（单关键词失败不影响其他）。

    通用 AI 主题之外再按技能定向查 Security/MCP/Eval/Frontend/Mobile/Math/Data，
    定向结果不受通用 limit 截断（否则缺口技能永远排不进来）。
    """
    items: list[LearningItem] = []
    seen: set[str] = set()
    for keyword in GOOGLE_KEYWORDS:
        try:
            q = urllib.parse.urlencode({"keywords": keyword})
            body = fetch_bytes(f"{GOOGLE_CATALOG}?{q}", timeout=timeout,
                               headers={"User-Agent": "LearningRouter/1.2"})
            for item in parse_google_catalog(body.decode("utf-8", "ignore"), limit=limit):
                if item.url not in seen:
                    seen.add(item.url)
                    items.append(item)
        except Exception:
            continue
        if len(items) >= limit:
            break
    items = items[:max(1, int(limit))]
    for skill, keywords in GOOGLE_TARGETED_KEYWORDS.items():
        for keyword in keywords:
            try:
                q = urllib.parse.urlencode({"keywords": keyword})
                body = fetch_bytes(f"{GOOGLE_CATALOG}?{q}", timeout=timeout,
                                   headers={"User-Agent": "LearningRouter/1.2"})
                for item in parse_google_catalog(body.decode("utf-8", "ignore"),
                                                 limit=3, target_skill=skill):
                    if item.url not in seen:
                        seen.add(item.url)
                        items.append(item)
            except Exception:
                continue
    return items


def fetch_courses(limit: int = 25, timeout: int = 20, sitemap_limit: int = 35,
                  google_limit: int = 15, check_liveness: bool = False,
                  liveness_cap: int = 60, liveness_checker=None) -> list[LearningItem]:
    """MS Learn + DLAI Sitemap + Google Skills 目录 + 人工种子合并去重。

    任一子源失败只降级该子源；种子目录兜底，站点不会因单源失败空白。
    check_liveness=True 时对合并结果做存活检查（顺序、限量），死链自动标记。
    """
    items: list[LearningItem] = []
    try:
        q = urllib.parse.urlencode({"type": "modules", "locale": "en-us"})
        # MS Learn 全量目录 JSON 超过默认 5MB 上限（实测 >5MB），单独放宽到 32MB
        body = fetch_bytes(f"{MSLEARN_API}?{q}", timeout=timeout, max_bytes=32 * 1024 * 1024,
                           headers={"User-Agent": "LearningRouter/1.2"})
        catalog = json.loads(body.decode("utf-8"))
        items += parse_mslearn_catalog(catalog, limit)
        items += parse_mslearn_targeted(catalog, limit_per_skill=2)
    except Exception:
        pass
    try:
        items += fetch_dlai_sitemap(sitemap_limit, timeout)
    except Exception:
        pass
    try:
        items += fetch_google_skills(google_limit, timeout)
    except Exception:
        pass
    items += seed_items()
    items = [assign_course_primary_skill(i) for i in dedup_items(items)]
    # 存活检查限量时优先查定向/种子主课程，保证路线每技能至少一门被查到。
    items.sort(key=lambda i: (0 if (i.extra.get("targeted_skill") or i.extra.get("curated")) else 1,
                              0 if primary_skill_of(i) else 1))
    if check_liveness:
        from ..liveness import annotate_liveness, check_url
        annotate_liveness(items, cap=liveness_cap,
                          checker=liveness_checker or check_url)
    return items


def sample_items() -> list[LearningItem]:
    return [assign_course_primary_skill(i) for i in dedup_items(
        parse_mslearn_catalog(SAMPLE_MSLEARN)
        + parse_mslearn_targeted(SAMPLE_MSLEARN)
        + parse_sitemap_courses(SAMPLE_SITEMAP)
        + parse_sitemap_targeted(SAMPLE_SITEMAP)
        + parse_google_catalog(SAMPLE_GOOGLE_CATALOG)
        + seed_items())]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="外部课程目录采集（MS Learn API + 人工种子）")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    items = sample_items() if args.sample else fetch_courses()
    text = json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已写入 {args.output}，共 {len(items)} 条")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
