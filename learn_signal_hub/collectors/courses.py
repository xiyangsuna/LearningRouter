"""外部课程目录采集器：Microsoft Learn API 直连 + 人工种子目录。

分级接入（实测结论）：
- Microsoft Learn：learn.microsoft.com/api/catalog/ 公开 JSON，API 直连；
- DeepLearning.AI / Google Skills / AWS Skill Builder / Coursera / edX：
  无可用公开目录 API（Coursera 405、edX 401 实测），走人工种子目录，
  只存标题/链接/技能映射，不爬目录、不搬运课程内容。
种子条目 extra.curated=True，链接以平台官方页为准，季度复核。
"""
from __future__ import annotations

import argparse
import json
import urllib.parse
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem, safe_float
from .rss_aggregator import dedup_items, tag_item

MSLEARN_API = "https://learn.microsoft.com/api/catalog/"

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
    {"platform": "Microsoft Learn", "title": "Azure OpenAI 学习路径（种子入口）",
     "url": "https://learn.microsoft.com/en-us/training/paths/get-started-openai/",
     "free": True, "skills": ["LLM", "Backend", "Eval"]},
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
                   "products": m.get("products") or []})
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
                   "seed_skills": list(seed["skills"])})
        items.append(tag_item(item))
    return items


def fetch_courses(limit: int = 20, timeout: int = 20) -> list[LearningItem]:
    """MS Learn 实时目录 + 人工种子合并去重；API 失败时种子兜底不报错。"""
    items: list[LearningItem] = []
    try:
        q = urllib.parse.urlencode({"type": "modules", "locale": "en-us"})
        # MS Learn 全量目录 JSON 超过默认 5MB 上限（实测 >5MB），单独放宽到 32MB
        body = fetch_bytes(f"{MSLEARN_API}?{q}", timeout=timeout, max_bytes=32 * 1024 * 1024,
                           headers={"User-Agent": "LearningRouter/1.0"})
        items += parse_mslearn_catalog(json.loads(body.decode("utf-8")), limit)
    except Exception:
        pass  # 种子目录兜底，站点不会因单源失败空白
    items += seed_items()
    return dedup_items(items)


def sample_items() -> list[LearningItem]:
    return dedup_items(parse_mslearn_catalog(SAMPLE_MSLEARN) + seed_items())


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
