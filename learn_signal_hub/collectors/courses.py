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
     "free": True, "skills": ["LLM", "Backend", "Eval"]},
    {"platform": "DeepLearning.AI", "title": "AI Agents in LangGraph",
     "url": "https://www.deeplearning.ai/short-courses/ai-agents-in-langgraph/",
     "free": True, "skills": ["Agent", "Python"]},
    {"platform": "DeepLearning.AI", "title": "Functions, Tools and Agents with LangChain",
     "url": "https://www.deeplearning.ai/short-courses/functions-tools-agents-langchain/",
     "free": True, "skills": ["Agent", "MCP", "Python"]},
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
     "free": True, "skills": ["LLM", "Backend"]},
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
     "free": True, "skills": ["DevOps", "Backend"]},
    {"platform": "Databricks", "title": "Databricks Academy 培训入口",
     "url": "https://www.databricks.com/learn/training",
     "free": True, "skills": ["AI", "Data"]},
    {"platform": "Oracle", "title": "Oracle Java 官方教程（OCP 备考）",
     "url": "https://docs.oracle.com/javase/tutorial/",
     "free": True, "skills": ["Java", "Backend"]},
    {"platform": "腾讯云", "title": "腾讯云教育培训入口（FDE/TCCA 备考）",
     "url": "https://cloud.tencent.com/edu",
     "free": True, "skills": ["AI", "FDE"]},
    {"platform": "阿里云", "title": "阿里云大学培训入口（ACP 备考）",
     "url": "https://edu.aliyun.com/",
     "free": True, "skills": ["AI", "Java"]},
    {"platform": "GitHub", "title": "GitHub Skills 官方练习（GH-900 备考）",
     "url": "https://skills.github.com/",
     "free": True, "skills": ["Project", "DevOps"]},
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


def parse_mslearn_catalog(data: dict, limit: int = 20) -> list[LearningItem]:
    modules = [m for m in (data.get("modules") or []) if isinstance(m, dict) and is_ai_course(m)]
    modules.sort(key=lambda m: safe_float(m.get("popularity")), reverse=True)
    items = []
    for m in modules[:max(1, int(limit))]:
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
                   "liveness_status": "unknown", "liveness_checked_at": ""})
        item = tag_item(item)
        levels = [str(x).lower() for x in (m.get("levels") or [])]
        if "beginner" in levels:
            item.difficulty = "入门"
        elif "advanced" in levels:
            item.difficulty = "高级"
        elif levels:
            item.difficulty = "中级"
        items.append(item)
    return [i for i in items if i.title and i.url]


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
                   "liveness_status": "unknown", "liveness_checked_at": ""})
        items.append(tag_item(item))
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
        items.append(tag_item(item))
    return [i for i in items if i.title and i.url]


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


def parse_google_catalog(html_text: str, limit: int = 15) -> list[LearningItem]:
    """解析 Google Skills 目录页内嵌 JSON（pagedSearchResults）。"""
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
        if not is_ai_course({"title": title, "summary": desc, "products": [],
                             "subjects": [], "roles": []}):
            continue
        item = LearningItem(
            title=title, url=url, source="courses", source_type="course",
            platform="Google Skills", summary=desc[:400] or f"Google Skills 课程：{title}。",
            tags=["Course"],
            extra={"free": True, "curated": False, "discovery": "catalog",
                   "duration_minutes": _parse_duration_minutes(str(row.get("duration") or "")),
                   "credential_type": row.get("credentialType") or "",
                   "liveness_status": "unknown", "liveness_checked_at": ""})
        item = tag_item(item)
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
    return parse_sitemap_courses(body.decode("utf-8", "ignore"), limit=limit)


def fetch_google_skills(limit: int = 15, timeout: int = 20) -> list[LearningItem]:
    """按主题关键词逐个查 Google Skills 目录，合并去重（单关键词失败不影响其他）。"""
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
    return items[:max(1, int(limit))]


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
        items += parse_mslearn_catalog(json.loads(body.decode("utf-8")), limit)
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
    items = dedup_items(items)
    if check_liveness:
        from ..liveness import annotate_liveness, check_url
        annotate_liveness(items, cap=liveness_cap,
                          checker=liveness_checker or check_url)
    return items


def sample_items() -> list[LearningItem]:
    return dedup_items(parse_mslearn_catalog(SAMPLE_MSLEARN)
                       + parse_sitemap_courses(SAMPLE_SITEMAP)
                       + parse_google_catalog(SAMPLE_GOOGLE_CATALOG)
                       + seed_items())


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
