"""岗位技能信号采集器：HN Who is Hiring / RemoteOK / Arbeitnow。

只做技能需求聚合：条目保留标题+摘要+原文链接（回链署名），
技能雷达按规范技能名计数。不爬登录墙平台（Boss/拉勾等）。
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem
from ..skills import (extract_job_skills, extract_non_skill_requirements,
                      job_radar, job_skill_counts)
from .rss_aggregator import tag_item

HN_API = "https://hn.algolia.com/api/v1"
REMOTEOK_API = "https://remoteok.com/api"
ARBEITNOW_API = "https://www.arbeitnow.com/api/job-board-api"
V2EX_JOBS_API = "https://www.v2ex.com/api/topics/show.json?node_name=jobs"
# 第二个国内公开源评估（2026-12-13 实测）：掘金招聘/搜索公开路由不可用
# （search API 返回“请求路由不存在”、/rss 断连、RSSHub 镜像 403），
# OSChina 只有新闻 RSS、无岗位 RSS。故 v1.5 国内岗位源只接入 V2EX 酷工作。
DOMESTIC_SOURCE_NOTES = {
    "v2ex-jobs": "V2EX 酷工作公开 API，已接入",
    "juejin": "掘金招聘专栏/RSS 公开路由实测不可用，未接入",
    "oschina": "OSChina 只有新闻 RSS、无公开岗位 RSS，未接入",
}

_RELEVANT = ("engineer", "developer", "software", "ai", "ml", "data", "python",
             "java", "frontend", "backend", "full stack", "fullstack", "devops",
             "platform", "开发", "工程师", "算法", "前端", "后端")

SAMPLE_REMOTEOK = [
    {"last_updated": 1797079213, "legal": "Please link back to Remote OK."},
    {"position": "Senior AI Agent Engineer", "company": "Example AI",
     "url": "https://remoteok.com/remote-jobs/example-ai-agent-engineer",
     "tags": ["ai", "python", "llm", "agent"], "location": "Remote",
     "date": "2026-12-11T12:40:14+00:00",
     "description": "Build LLM agents with RAG, tool calling and evaluation pipelines in Python. Kubernetes experience a plus.",
     "salary_min": "120000", "salary_max": "180000"},
    {"position": "Java Backend Developer", "company": "Example Cloud",
     "url": "https://remoteok.com/remote-jobs/example-java-backend",
     "tags": ["java", "spring", "backend"], "location": "Remote (EU)",
     "date": "2026-12-10T09:00:00+00:00",
     "description": "Spring Boot microservices, PostgreSQL, Docker, API design for AI platform.",
     "salary_min": "90000", "salary_max": "140000"},
]
SAMPLE_ARBEITNOW = {"data": [{
    "slug": "ai-engineer-berlin-1", "company_name": "Beispiel GmbH",
    "title": "AI Engineer (LLM / RAG)", "url": "https://www.arbeitnow.com/jobs/example-ai-engineer",
    "description": "<p>Build RAG systems with Python, embeddings and evaluation. Prompt engineering and MCP tooling experience welcome.</p>",
    "tags": ["AI", "Python", "RAG"], "location": "Berlin", "remote": True,
    "created_at": 1797000000,
}]}
SAMPLE_HN_STORY = {"id": 50716606, "title": "Ask HN: Who is hiring? (December 2026)",
                   "children": [{
                       "id": 50720001, "author": "exampleco",
                       "created_at": "2026-12-01T17:00:00.000Z",
                       "text": "ExampleCo | Senior Agent Engineer | Remote | We build LangGraph agents with RAG and tool calling. Python, evaluation with Langfuse, Kubernetes. Apply via our site."}]}
SAMPLE_V2EX_JOBS = [
    {"id": 1264103, "title": "远程 Go 后端开发工程师",
     "url": "https://www.v2ex.com/t/1264103",
     "content": "薪资：20K。岗位职责：负责后端 API 设计、微服务与数据服务开发，要求熟悉 Go、PostgreSQL、Redis、Docker。远程办公，投递简历。",
     "created": 1797079213, "member": {"username": "exampleco"},
     "node": {"name": "jobs", "title": "酷工作"}, "replies": 3},
    {"id": 1264105, "title": "AI 对初级岗位的冲击，美国已经走在前了",
     "url": "https://www.v2ex.com/t/1264105",
     "content": "讨论 AI 对初级岗位的影响，不是招聘帖。",
     "created": 1797079213, "member": {"username": "discuss"},
     "node": {"name": "jobs", "title": "酷工作"}, "replies": 20},
]


def _strip_html(text: str) -> str:
    # 先反转义再去标签，处理双重转义的 HTML（&lt;div&gt;），避免摘要露出原始标签
    plain = html_lib.unescape(text or "")
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = html_lib.unescape(plain)
    return re.sub(r"\s+", " ", plain).strip()


def _relevant(title: str, text: str, tags: list | None = None) -> bool:
    blob = f"{title} {text} {' '.join(tags or [])}".lower()
    return bool(extract_job_skills(blob)) or any(k in blob for k in _RELEVANT)


def _redact_contacts(text: str) -> str:
    text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[联系方式已隐藏]", text or "")
    text = re.sub(r"(微信|vx|VX|wechat)\s*[:：]?\s*[A-Za-z0-9_\-]{5,}",
                  r"\1：[联系方式已隐藏]", text, flags=re.I)
    return text


def _job_item(title: str, url: str, platform: str, summary: str,
              company: str = "", location: str = "", remote=None,
              published_at: str = "", salary: str = "", author: str = "",
              region: str = "overseas", node: str = "",
              source_platform: str = "") -> LearningItem:
    summary = _redact_contacts(summary or "")
    skills = extract_job_skills(f"{title} {summary}")
    item = LearningItem(
        title=title, url=url, source="jobs", source_type="job", platform=platform,
        summary=summary[:600], author=author or company, tags=["Job", "Career"],
        published_at=published_at, heat=float(len(skills) * 5),
        job_skills=skills,
        extra={"company": company, "location": location, "remote": remote,
               "salary": salary, "attribution": platform,
               "region": region, "node": node,
               "source_platform": source_platform or platform,
               "non_skill_requirements": extract_non_skill_requirements(
                   f"{title} {summary}")})
    return tag_item(item)


_V2EX_RECRUITING = ("招", "招聘", "在招", "岗位职责", "薪资", "投递", "简历", "全职",
                    "兼职", "远程办公", "开发工程师", "工程师", "架构师", "算法工程师",
                    "hiring", "apply")
_V2EX_DISCUSSION = ("对初级岗位的冲击", "讨论", "怎么看", "求助", "吐槽", "请教")
_SALARY_RE = re.compile(r"(?:薪资|工资|月薪)?\s*[:：]?\s*(\d+(?:\.\d+)?\s*[kK](?:\s*[-~–—]\s*\d+(?:\.\d+)?\s*[kK])?|\d+\s*[-~–—]\s*\d+\s*[kK])")
_CITIES = ("北京", "上海", "深圳", "广州", "杭州", "成都", "南京", "武汉", "西安", "苏州",
           "远程", "Remote", "remote")


def _v2ex_location(title: str, content: str) -> str:
    for bracket in re.findall(r"[\[【]([^\]】]{1,30})[\]】]", title or ""):
        for city in _CITIES:
            if city.lower() in bracket.lower():
                return city
    blob = f"{title} {content}"
    for city in _CITIES:
        if city.lower() in blob.lower():
            return city
    return ""


def parse_v2ex_jobs(data: list, limit: int = 30) -> list[LearningItem]:
    """解析 V2EX 酷工作节点：只保留有招聘证据的帖子，过滤纯讨论帖。"""
    items = []
    for row in data or []:
        if not isinstance(row, dict) or not row.get("title"):
            continue
        title = _strip_html(str(row.get("title") or ""))
        content = _strip_html(str(row.get("content") or row.get("content_rendered") or ""))
        blob = f"{title} {content}"
        strong = ("岗位职责", "薪资", "投递", "简历", "在招", "全职", "兼职",
                  "远程办公", "工作地点", "任职要求")
        if "不是招聘" in blob or "非招聘" in blob:
            continue
        if any(k in title for k in _V2EX_DISCUSSION) and not any(k in blob for k in strong):
            continue
        if any(k in blob for k in _V2EX_DISCUSSION) and not any(k in blob for k in strong):
            continue
        if not any(k in blob.lower() for k in _V2EX_RECRUITING):
            continue
        if not _relevant(title, content):
            continue
        salary_match = _SALARY_RE.search(blob)
        created = row.get("created") or row.get("last_modified")
        published = (datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                     if isinstance(created, (int, float)) else "")
        member = row.get("member") or {}
        item = _job_item(
            title=title, url=str(row.get("url") or f"https://www.v2ex.com/t/{row.get('id')}"),
            platform="V2EX 酷工作", summary=content,
            company="", location=_v2ex_location(title, content),
            remote=("远程" in blob), published_at=published,
            salary=(salary_match.group(1).replace(" ", "") if salary_match else ""),
            author=str(member.get("username") or "") if isinstance(member, dict) else "",
            region="domestic", node="jobs", source_platform="v2ex-jobs")
        item.heat += float(row.get("replies") or 0)
        items.append(item)
        if len(items) >= max(1, int(limit)):
            break
    return [i for i in items if i.url]


def fetch_v2ex_jobs(limit: int = 30, timeout: int = 15) -> list[LearningItem]:
    return parse_v2ex_jobs(_fetch_json(V2EX_JOBS_API, timeout), limit)


def parse_remoteok(data: list, limit: int = 30) -> list[LearningItem]:
    items = []
    for row in data or []:
        if not isinstance(row, dict) or not row.get("position"):
            continue  # 首条是 legal 说明，跳过
        desc = _strip_html(row.get("description") or "")
        tags = row.get("tags") or []
        if not _relevant(row["position"], desc, tags):
            continue
        salary = ""
        if row.get("salary_min") and str(row["salary_min"]) != "0":
            salary = f"${row['salary_min']}-${row.get('salary_max', '')}"
        items.append(_job_item(
            title=f"{row['position']} @ {row.get('company', '')}".strip(" @"),
            url=row.get("url") or row.get("apply_url") or "",
            platform="Remote OK", summary=desc,
            company=row.get("company") or "", location=row.get("location") or "",
            remote=True, published_at=row.get("date") or "", salary=salary))
        if len(items) >= max(1, int(limit)):
            break
    return [i for i in items if i.url]


def parse_arbeitnow(data: dict, limit: int = 30) -> list[LearningItem]:
    items = []
    for row in (data.get("data") or []):
        if not isinstance(row, dict) or not row.get("title"):
            continue
        desc = _strip_html(row.get("description") or "")
        if not _relevant(row["title"], desc, row.get("tags") or []):
            continue
        created = row.get("created_at")
        published = (datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                     if isinstance(created, (int, float)) else "")
        items.append(_job_item(
            title=f"{row['title']} @ {row.get('company_name', '')}".strip(" @"),
            url=row.get("url") or "", platform="Arbeitnow", summary=desc,
            company=row.get("company_name") or "", location=row.get("location") or "",
            remote=bool(row.get("remote")), published_at=published))
        if len(items) >= max(1, int(limit)):
            break
    return [i for i in items if i.url]


def parse_hn_hiring(story: dict, limit: int = 40) -> list[LearningItem]:
    items = []
    for child in (story.get("children") or [])[:max(1, int(limit))]:
        text = _strip_html(child.get("text") or "")
        if len(text) < 40:
            continue
        segments = [s.strip() for s in re.split(r"[|\n]", text) if s.strip()]
        first = segments[0] if segments else ""
        title = (" | ".join(segments[:2])[:110] or "HN Who is Hiring 岗位")
        cid = child.get("id") or ""
        items.append(_job_item(
            title=title, url=f"https://news.ycombinator.com/item?id={cid}",
            platform="Hacker News", summary=text,
            company=first[:60],
            author=child.get("author") or "",
            published_at=child.get("created_at") or ""))
    return items


def _fetch_json(url: str, timeout: int) -> object:
    body = fetch_bytes(url, timeout=timeout, headers={"User-Agent": "LearningRouter/1.0"})
    return json.loads(body.decode("utf-8"))


def fetch_hn_hiring(limit: int = 40, timeout: int = 15) -> list[LearningItem]:
    q = urllib.parse.urlencode({"tags": "story", "query": "Who is hiring", "hitsPerPage": 20})
    data = _fetch_json(f"{HN_API}/search_by_date?{q}", timeout)
    story_id = None
    for hit in data.get("hits", []):
        if str(hit.get("title") or "").startswith("Ask HN: Who is hiring"):
            story_id = hit.get("objectID")
            break
    if not story_id:
        raise RuntimeError("未找到 Ask HN: Who is hiring 帖子")
    story = _fetch_json(f"{HN_API}/items/{story_id}", timeout)
    return parse_hn_hiring(story, limit)


def fetch_jobs(limit_per_source: int = 30, timeout: int = 15) -> list[LearningItem]:
    items: list[LearningItem] = []
    errors = []
    for name, fetch in (
            ("v2ex_jobs", lambda: fetch_v2ex_jobs(limit_per_source, timeout)),
            ("hn_hiring", lambda: fetch_hn_hiring(limit_per_source, timeout)),
            ("remoteok", lambda: parse_remoteok(_fetch_json(REMOTEOK_API, timeout), limit_per_source)),
            ("arbeitnow", lambda: parse_arbeitnow(_fetch_json(ARBEITNOW_API, timeout), limit_per_source))):
        try:
            items += fetch()
        except Exception as exc:  # 单个岗位源失败不影响其他源
            errors.append(f"{name}: {exc}")
    if not items:
        raise RuntimeError("；".join(errors) or "岗位信号采集为空")
    return items


def sample_items() -> list[LearningItem]:
    return (parse_v2ex_jobs(SAMPLE_V2EX_JOBS) + parse_hn_hiring(SAMPLE_HN_STORY)
            + parse_remoteok(SAMPLE_REMOTEOK) + parse_arbeitnow(SAMPLE_ARBEITNOW))


__all__ = ["fetch_jobs", "fetch_hn_hiring", "fetch_v2ex_jobs", "parse_remoteok",
           "parse_arbeitnow", "parse_hn_hiring", "parse_v2ex_jobs", "sample_items",
           "job_skill_counts", "job_radar", "extract_job_skills", "Counter",
           "DOMESTIC_SOURCE_NOTES"]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="岗位技能信号采集（HN/RemoteOK/Arbeitnow）")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--radar", action="store_true", help="只输出技能雷达")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_jobs()
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    payload = job_radar(items) if args.radar else [i.to_dict() for i in items]
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已写入 {args.output}，共 {len(items)} 条岗位")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
