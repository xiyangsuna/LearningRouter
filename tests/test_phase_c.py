"""Phase C / v1.5 测试：国内岗位、课程主技能、SRS、事件合并、证书推荐、周报、自评、健康历史。"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.collectors.courses import (
    COURSE_SKILL_EVIDENCE, ROUTE_COURSE_SKILLS, assign_course_primary_skill,
    course_primary_skill, course_skill_coverage, parse_google_catalog,
    parse_mslearn_targeted, parse_sitemap_targeted, primary_skill_of,
    seed_items)
from learn_signal_hub.collectors.jobs import (
    DOMESTIC_SOURCE_NOTES, SAMPLE_V2EX_JOBS, parse_v2ex_jobs)
from learn_signal_hub.collectors.rss_aggregator import dedup_items
from learn_signal_hub.models import LearningItem
from learn_signal_hub.pipeline.cert_recommend import recommend_certs
from learn_signal_hub.pipeline.events import cluster_events, event_metrics
from learn_signal_hub.pipeline.recommend import (
    build_profile, calibrate_mastery, next_review_state, profile_summary,
    review_queue, review_schedule)
from learn_signal_hub.pipeline.route import build_route
from learn_signal_hub.pipeline.weekly import build_weekly, render_weekly_markdown
from learn_signal_hub.site import build_site_data
from learn_signal_hub.skills import job_radar, radar_regions, region_of
from learn_signal_hub.storage import LearningStore

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)


def course_item(id, title, skills, summary="", liveness="alive", dur=60,
                diff="入门", extra=None):
    meta = {"liveness_status": liveness, "duration_minutes": dur}
    if extra:
        meta.update(extra)
    return {"id": id, "title": title, "url": f"https://example.com/{id}",
            "source": "t", "platform": "t", "item_type": "course",
            "skills": skills, "tags": [], "summary": summary, "score": 50,
            "heat": 0.5, "difficulty": diff,
            "published_at": "2026-12-01T00:00:00+00:00", "meta": meta}


def job_item(id, title, skills, region, platform="Remote OK"):
    return {"id": id, "title": title, "url": f"https://example.com/{id}",
            "source": "jobs", "platform": platform, "item_type": "job",
            "skills": skills, "job_skills": skills, "tags": [],
            "summary": title, "score": 40, "heat": 0.4,
            "published_at": "2026-12-12T00:00:00+00:00",
            "meta": {"region": region}}


def learning_course(id, title, skills, summary=""):
    item = LearningItem(title=title, url=f"https://example.com/{id}",
                        source="courses", platform="Test Courses",
                        item_type="course", skills=skills, summary=summary,
                        extra={"liveness_status": "alive",
                               "duration_minutes": 60})
    assign_course_primary_skill(item)
    return item


# ---------- 1. 国内岗位 ----------

def test_v2ex_parser_recruiting_discussion_and_redaction():
    import copy
    data = copy.deepcopy(SAMPLE_V2EX_JOBS)
    data[0]["content"] += " 联系电话 13800000000，微信 example_wx。"
    items = parse_v2ex_jobs(data)
    assert len(items) == 1, [i.title for i in items]
    job = items[0]
    assert job.title == "远程 Go 后端开发工程师"
    assert job.platform == "V2EX 酷工作"
    assert job.extra["region"] == "domestic"
    assert job.extra["source_platform"] == "v2ex-jobs"
    assert job.extra["salary"] == "20K"
    assert "Backend" in job.job_skills
    assert region_of(job.to_dict()) == "domestic"
    assert "13800000000" not in job.summary
    assert "example_wx" not in job.summary
    assert "联系方式已隐藏" in job.summary
    assert "AI 对初级岗位的冲击" not in [i.title for i in items]
    assert any("掘金" in n for n in DOMESTIC_SOURCE_NOTES.values())
    assert any("OSChina" in n or "开源中国" in n
               for n in DOMESTIC_SOURCE_NOTES.values())


def test_dedup_prefers_job_over_discussion_same_url():
    url = "https://www.v2ex.com/t/1264103"
    discussion = LearningItem(
        title="远程 Go 后端开发工程师", url=url, source="v2ex",
        platform="V2EX", item_type="news", summary="讨论", heat=9,
        tags=["V2EX"])
    job = LearningItem(
        title="远程 Go 后端开发工程师", url=url, source="jobs",
        platform="V2EX 酷工作", item_type="job", summary="岗位职责",
        job_skills=["Backend"], extra={"region": "domestic"})
    out = dedup_items([discussion, job])
    assert len(out) == 1
    assert out[0].item_type == "job"
    assert out[0].extra.get("region") == "domestic"
    assert "V2EX" in out[0].tags


def test_radar_regions_split():
    items = [
        job_item("d1", "国内 Agent 工程师", ["Agent", "Python"], "domestic",
                 "V2EX 酷工作"),
        job_item("d2", "国内后端工程师", ["Backend", "Python"], "domestic",
                 "V2EX 酷工作"),
        job_item("o1", "Overseas Agent Engineer", ["Agent"], "overseas"),
        job_item("o2", "Overseas Data Engineer", ["Data"], "overseas"),
    ]
    regions = radar_regions(items, my_skills=["Python"])
    assert regions["domestic"]["total"] == 2
    assert regions["overseas"]["total"] == 2
    assert regions["all"]["total"] == 4
    dom = {r["skill"]: r for r in regions["domestic"]["rows"]}
    assert dom["Python"]["mentions"] == 2 and dom["Python"]["share"] == 1.0
    assert "Agent" in dom
    all_rows = {r["skill"]: r for r in regions["all"]["rows"]}
    assert all_rows["Agent"]["domestic_mentions"] == 1
    assert all_rows["Agent"]["overseas_mentions"] == 1
    assert all_rows["Agent"]["domestic_share"] == 0.5
    dom_radar = job_radar(items, region="domestic")
    assert {r["skill"] for r in dom_radar} >= {"Agent", "Python", "Backend"}
    assert all(r["share"] <= 1.0 for r in dom_radar)


def test_storage_job_signal_region_and_migration():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "old.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE job_signals (day TEXT NOT NULL, skill TEXT NOT NULL, "
            "mentions INTEGER DEFAULT 0, total INTEGER DEFAULT 0, "
            "PRIMARY KEY (day, skill))")
        conn.execute(
            "INSERT INTO job_signals VALUES ('2026-12-12', 'Agent', 3, 10)")
        conn.commit()
        conn.close()
        with LearningStore(db) as store:
            cols = {r[1] for r in store.conn.execute(
                "PRAGMA table_info(job_signals)")}
            assert "region" in cols
            row = store.conn.execute(
                "SELECT region, mentions FROM job_signals").fetchone()
            assert row[0] == "overseas" and row[1] == 3
            store.record_job_signals("2026-12-13", {"Agent": 2, "Python": 1},
                                     4, region="domestic")
            store.record_job_signals("2026-12-13", {"Agent": 5}, 8,
                                     region="overseas")
            all_rows = {r["skill"]: r for r in store.job_radar(days=30)}
            assert all_rows["Agent"]["mentions"] == 10
            assert all_rows["Agent"]["share"] == round(10 / 22, 3)
            dom_rows = {r["skill"]: r for r in store.job_radar(
                days=30, region="domestic")}
            assert dom_rows["Agent"]["mentions"] == 2
            assert dom_rows["Agent"]["share"] == 0.5
            trend = store.job_radar_trend(days=14, region="domestic")
            assert "Agent" in trend["skills"]


# ---------- 2. 课程主技能 ----------

def test_course_primary_skill_regressions():
    kube = LearningItem(
        title="Kubernetes 官方教程", url="https://example.com/k8s",
        source="courses", platform="Kubernetes", item_type="course",
        skills=["Backend", "DevOps"], summary="Kubernetes 集群与容器编排")
    assign_course_primary_skill(kube)
    assert kube.extra["primary_skill"] == "DevOps"
    assert kube.skills[0] == "DevOps"

    systems = LearningItem(
        title="Building Systems with the ChatGPT API",
        url="https://example.com/systems", source="courses",
        platform="DeepLearning.AI", item_type="course",
        skills=["Eval", "LLM"], summary="Build LLM systems with ChatGPT API")
    assign_course_primary_skill(systems)
    assert systems.extra["primary_skill"] == "LLM", systems.extra

    mcp = LearningItem(
        title="MCP: Build Rich-Context AI Apps with Anthropic",
        url="https://example.com/mcp", source="courses",
        platform="DeepLearning.AI", item_type="course", skills=["Agent"],
        summary="Model Context Protocol tools")
    assign_course_primary_skill(mcp)
    assert mcp.extra["primary_skill"] == "MCP", mcp.extra

    ev = LearningItem(
        title="Evaluating AI Agents", url="https://example.com/eval",
        source="courses", platform="DeepLearning.AI", item_type="course",
        skills=["Agent"], summary="Evaluation and benchmark for agents")
    assign_course_primary_skill(ev)
    assert ev.extra["primary_skill"] == "Eval", ev.extra

    sec = LearningItem(
        title="Describe security and compliance concepts",
        url="https://example.com/sec", source="courses",
        platform="Microsoft Learn", item_type="course", skills=["Backend"],
        summary="Security concepts and compliance")
    assign_course_primary_skill(sec)
    assert sec.extra["primary_skill"] == "Security", sec.extra

    js = LearningItem(
        title="JavaScript RAG Web Apps", url="https://example.com/jsrag",
        source="courses", platform="DeepLearning.AI", item_type="course",
        skills=["Java"], summary="JavaScript frontend RAG apps")
    assign_course_primary_skill(js)
    assert js.extra["primary_skill"] != "Java", js.extra


def test_seed_course_coverage_all_route_skills():
    seeds = seed_items()
    coverage = course_skill_coverage(seeds)
    missing = [s for s in ROUTE_COURSE_SKILLS if coverage[s]["total"] < 1]
    assert not missing, f"种子课程缺主技能: {missing} coverage={coverage}"
    for skill in ("Security", "MCP", "Eval"):
        assert coverage[skill]["total"] >= 1
        assert coverage[skill]["examples"] or coverage[skill]["total"] >= 1


def test_targeted_course_parsers():
    ms = {"modules": [
        {"title": "Describe security and compliance concepts",
         "url": "https://learn.microsoft.com/training/modules/sec/",
         "summary": "Security concepts", "products": ["Azure"],
         "subjects": ["security"], "popularity": 10},
        {"title": "Introduction to MCP Server",
         "url": "https://learn.microsoft.com/training/modules/mcp-server/",
         "summary": "Model Context Protocol server", "products": ["Azure"],
         "subjects": ["mcp"], "popularity": 9},
        {"title": "Build your first HTML webpage",
         "url": "https://learn.microsoft.com/training/modules/html/",
         "summary": "HTML frontend basics", "products": ["Web"],
         "subjects": ["html"], "popularity": 8},
    ]}
    targeted = parse_mslearn_targeted(ms, limit_per_skill=1)
    primaries = {i.extra.get("primary_skill") for i in targeted}
    assert {"Security", "MCP", "Frontend"} <= primaries, primaries

    xml = """<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url><loc>https://www.deeplearning.ai/courses/mcp-build-rich-context-ai-apps-with-anthropic</loc><lastmod>2026-12-01</lastmod></url>
    <url><loc>https://www.deeplearning.ai/courses/evaluating-ai-agents</loc><lastmod>2026-12-01</lastmod></url>
    <url><loc>https://www.deeplearning.ai/specializations/mathematics-for-machine-learning-and-data-science</loc><lastmod>2026-12-01</lastmod></url>
    </urlset>"""
    sitemap = parse_sitemap_targeted(xml, limit_per_skill=1)
    primaries = {i.extra.get("primary_skill") for i in sitemap}
    assert {"MCP", "Eval", "Math"} <= primaries, primaries

    html = """pagedSearchResults='{"searchResults":[
      {"path":"/course_templates/123","title":"Security Basics for Cloud","description":"security fundamentals","duration":"1 hour","level":"introductory"},
      {"path":"/course_templates/456","title":"Cooking Basics","description":"cooking","duration":"1 hour","level":"introductory"}
    ]}'"""
    google = parse_google_catalog(html, target_skill="Security")
    assert len(google) == 1
    assert google[0].extra.get("primary_skill") == "Security"


def test_route_backend_step_not_kubernetes():
    items = [
        course_item("data1", "Data 基础课", ["Data"], dur=60),
        course_item("back1", "Backend API 基础课", ["Backend"], dur=90),
        course_item("kube1", "Kubernetes 官方教程", ["Backend", "DevOps"],
                    summary="Kubernetes 集群编排", dur=30),
        course_item("py1", "Python 入门课", ["Python"], dur=60),
        course_item("ai1", "AI 基础课", ["AI"], dur=60),
        course_item("llm1", "LLM 原理课", ["LLM"], dur=60),
        course_item("pr1", "Prompt 工程课", ["Prompt"], dur=60),
        course_item("ag1", "Agent 框架课", ["Agent"], dur=60),
        course_item("sec1", "Security 安全基础课", ["Security"], dur=60),
        course_item("job1", "Backend 工程师岗位", ["Backend"]),
    ]
    items[-1]["item_type"] = "job"
    route = build_route(
        items, state_map={}, profile={"role": "Java 开发", "my_skills": [],
                                      "target_certs": []},
        radar=[{"skill": "Backend", "mentions": 10, "share": 0.4,
                "delta7": 1, "trend": [1] * 14},
               {"skill": "Security", "mentions": 8, "share": 0.3,
                "delta7": 1, "trend": [1] * 14}],
        certs=[], now=NOW)
    backend_courses = [s for s in route["steps"]
                       if s["skill"] == "Backend" and s["kind"] == "course"]
    assert backend_courses
    assert all(s["id"] != "kube1" for s in backend_courses), backend_courses
    assert all(s.get("primary_skill") == "Backend" for s in backend_courses)
    assert route["course_coverage"]["DevOps"]["total"] >= 1


# ---------- 3. SRS ----------

def test_srs_ladder_and_mastery_effect():
    state = {"completed": True,
             "completed_at": "2026-12-12T12:00:00+00:00",
             "review": {"interval_idx": 0, "due_at": "", "last_at": "",
                        "count": 0, "lapses": 0, "last_result": ""}}
    sched = review_schedule(state, NOW)
    assert sched["due"] and sched["interval_days"] == 1
    nxt = next_review_state(state, True, NOW)
    assert nxt["interval_days"] == 3 and nxt["count"] == 1
    state2 = {**state, "review": {**nxt}}
    nxt2 = next_review_state(state2, True, NOW)
    assert nxt2["interval_days"] == 7
    forgot = next_review_state(state2, False, NOW)
    assert forgot["interval_days"] == 1 and forgot["lapses"] == 1

    items = [course_item("c1", "Agent 框架课", ["Agent"], dur=60)]
    remembered = build_profile(
        items, {"c1": {"completed": True,
                       "completed_at": "2026-12-01T00:00:00+00:00",
                       "review": {"interval_idx": 2,
                                  "due_at": "2026-12-20T00:00:00+00:00",
                                  "last_at": "2026-12-13T00:00:00+00:00",
                                  "count": 2, "lapses": 0,
                                  "last_result": "remembered"}}},
        {}, [], now=NOW)
    forgot_p = build_profile(
        items, {"c1": {"completed": True,
                       "completed_at": "2026-12-01T00:00:00+00:00",
                       "review": {"interval_idx": 0,
                                  "due_at": "2026-12-14T00:00:00+00:00",
                                  "last_at": "2026-12-13T00:00:00+00:00",
                                  "count": 2, "lapses": 1,
                                  "last_result": "forgot"}}},
        {}, [], now=NOW)
    assert remembered["evidence_mastery"]["Agent"] > \
        forgot_p["evidence_mastery"]["Agent"]
    queue = review_queue(items, {"c1": state}, now=NOW)
    assert len(queue) == 1 and queue[0]["kind"] == "srs_due"


def test_storage_review_flow_and_export_import():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "t.db"
        with LearningStore(db) as store:
            item = LearningItem(
                title="Agent 框架课", url="https://example.com/agent",
                source="courses", platform="Test", item_type="course",
                skills=["Agent"])
            store.upsert_item(item)
            store.set_state(item.id, "completed", True)
            got = store.get(item.id)
            assert got["state"]["review"]["due_at"]
            due = datetime.fromisoformat(got["state"]["review"]["due_at"])
            completed = datetime.fromisoformat(got["state"]["completed_at"])
            assert timedelta(days=0.9) <= due - completed <= timedelta(days=1.1)
            out = store.record_review(item.id, True, at=NOW.isoformat())
            assert out["state"]["review"]["interval_idx"] == 1
            assert out["state"]["review"]["count"] == 1
            out2 = store.record_review(item.id, False, at=NOW.isoformat())
            assert out2["state"]["review"]["interval_idx"] == 0
            assert out2["state"]["review"]["lapses"] == 1
            exported = store.export_state()
            entry = exported["states"][0]
            assert entry["review"]["lapses"] == 1
        db2 = Path(td) / "t2.db"
        with LearningStore(db2) as store2:
            store2.upsert_item(item)
            result = store2.import_state(exported)
            assert result["applied"] == 1
            got2 = store2.get(item.id)
            assert got2["state"]["review"]["lapses"] == 1
            old_export = {"version": 1, "profile": {"role": "Agent 开发工程师"},
                          "states": [{"id": item.id, "completed": True,
                                      "completed_at": "2026-12-12T00:00:00+00:00"}]}
            result2 = store2.import_state(old_export)
            assert result2["applied"] == 1


# ---------- 4. 事件合并 ----------

def test_event_clustering_and_false_merge_guard():
    items = [
        {"id": "hf1", "title": "Qwen3 32B model released",
         "url": "https://huggingface.co/Qwen/Qwen3-32B", "source": "hf",
         "platform": "Hugging Face", "item_type": "tool",
         "summary": "Qwen3 32B weights", "published_at": "2026-12-12",
         "extra": {"model_id": "Qwen/Qwen3-32B"}, "score": 80, "heat": 9},
        {"id": "gh1", "title": "Qwen3-32B release notes",
         "url": "https://github.com/QwenLM/Qwen3/releases/v1",
         "source": "github_releases", "platform": "GitHub Releases",
         "item_type": "project", "summary": "Qwen3 32B release",
         "published_at": "2026-12-12",
         "extra": {"repo": "QwenLM/Qwen3"}, "score": 70, "heat": 5},
        {"id": "news1", "title": "Qwen3 32B model released for developers",
         "url": "https://example.com/qwen3", "source": "rss",
         "platform": "Example News", "item_type": "news",
         "summary": "Qwen3 32B is available", "published_at": "2026-12-12",
         "extra": {}, "score": 60, "heat": 3},
        {"id": "other1", "title": "Llama model released for developers",
         "url": "https://example.com/llama", "source": "rss",
         "platform": "Example News", "item_type": "news",
         "summary": "Llama release", "published_at": "2026-12-12",
         "extra": {}, "score": 60, "heat": 3},
        {"id": "qwen25", "title": "Qwen2.5 32B model released",
         "url": "https://example.com/qwen25", "source": "rss",
         "platform": "Example News", "item_type": "news",
         "summary": "Qwen2.5 32B", "published_at": "2026-12-12",
         "extra": {}, "score": 60, "heat": 3},
    ]
    events, item_event = cluster_events(items)
    metrics = event_metrics(items, events)
    big = [e for e in events if e["count"] >= 3]
    assert len(big) == 1, events
    assert set(big[0]["item_ids"]) == {"hf1", "gh1", "news1"}
    assert metrics["clusters"] == 1 and metrics["merged_away"] == 2
    by_id = dict(item_event)
    assert by_id["other1"] != by_id["hf1"]
    assert by_id["qwen25"] != by_id["hf1"]


# ---------- 5. 证书推荐 + 周报 ----------

def _cert_fixture():
    courses = [
        learning_course("agent-c", "Agent 框架课", ["Agent"]),
        learning_course("rag-c", "RAG 入门课", ["RAG"]),
        learning_course("java-c", "Java 入门课", ["Java"]),
    ]
    certs = [
        {"code": "AI-103", "title": "Azure AI-103", "skills": ["Agent", "RAG"],
         "status": "active", "level": "Associate",
         "prep_courses": [
             {"title": "Agent 框架课", "url": "https://example.com/agent-c",
              "platform": "Test"},
             {"title": "RAG 入门课", "url": "https://example.com/rag-c",
              "platform": "Test"}]},
        {"code": "JAVA-1", "title": "Java Cert", "skills": ["Java"],
         "status": "active", "level": "Associate",
         "prep_courses": [{"title": "Java 入门课",
                           "url": "https://example.com/java-c",
                           "platform": "Test"}]},
        {"code": "AI-102", "title": "Azure AI-102", "skills": ["Agent"],
         "status": "retired", "replaced_by": "AI-103", "prep_courses": []},
    ]
    radar = [{"skill": "Agent", "mentions": 20, "share": 0.3, "delta7": 3},
             {"skill": "RAG", "mentions": 15, "share": 0.22, "delta7": 2},
             {"skill": "Java", "mentions": 5, "share": 0.05, "delta7": 0}]
    return courses, certs, radar


def test_cert_recommender_ranking_and_retired():
    courses, certs, radar = _cert_fixture()
    recs = recommend_certs(
        [c.to_dict() for c in courses], {},
        {"role": "Agent 开发工程师", "my_skills": [],
         "target_certs": ["AI-102"]}, radar, certs, top_n=3, now=NOW)
    assert recs and recs[0]["code"] == "AI-103", recs
    assert all(r["code"] != "AI-102" for r in recs)
    assert recs[0]["replaced_from"] == "AI-102"
    assert recs[0]["prep"]["alive"] == 2 and recs[0]["prep"]["total"] == 2
    assert recs[0]["reasons"]
    java = next(r for r in recs if r["code"] == "JAVA-1")
    assert recs[0]["score"] > java["score"]


def test_weekly_report_seeded_and_empty():
    items = [course_item("c1", "Agent 框架课", ["Agent"], dur=120),
             course_item("c2", "RAG 入门课", ["RAG"], dur=60)]
    states = {"c1": {"completed": True,
                     "completed_at": "2026-12-12T10:00:00+00:00",
                     "review": {"interval_idx": 0,
                                "due_at": "2026-12-13T10:00:00+00:00",
                                "count": 0, "lapses": 0,
                                "last_result": ""}}}
    radar = [{"skill": "Agent", "mentions": 20, "share": 0.3, "delta7": 4},
             {"skill": "RAG", "mentions": 10, "share": 0.2, "delta7": -2}]
    route = {"progress": {"progress_pct": 0.25, "completed_steps": 1,
                          "total_steps": 4},
             "steps": [{"id": "c1", "title": "Agent 框架课",
                        "completed": True},
                       {"id": "c2", "title": "RAG 入门课",
                        "completed": False, "is_current": True}],
             "weekly_plan": {"hours_per_week": 5,
                             "projected_finish_date": "2027-01-01",
                             "weeks": [{"week": 1, "titles": ["RAG 入门课"],
                                        "hours": 3}]}}
    weekly = build_weekly(items, states, {"role": "Agent 开发工程师"},
                          radar, route=route, now=NOW)
    assert weekly["completed_count"] == 1
    assert weekly["route_delta_steps"] == 1
    assert weekly["radar_movers_up"][0]["skill"] == "Agent"
    assert weekly["radar_movers_down"][0]["skill"] == "RAG"
    assert weekly["review_due_count"] == 1
    assert weekly["next_week_plan"]["titles"] == ["RAG 入门课"]
    md = render_weekly_markdown(weekly)
    assert "本周学习周报" in md and "下周计划" in md

    empty = build_weekly(items, {}, {}, radar, route=route, now=NOW)
    assert empty["empty"] is True
    assert "暂无" in empty["summary"]


# ---------- 6. 自评校准 ----------

def test_self_rating_calibration_rules():
    assert calibrate_mastery(0.9, "不会")[0] == 0.14
    assert calibrate_mastery(0.0, "了解")[0] == 0.15
    assert calibrate_mastery(0.9, "了解")[0] == 0.69
    assert calibrate_mastery(0.2, "熟练")[0] == 0.70
    prov = calibrate_mastery(0.5, "熟练")[1]
    assert prov == "自评熟练 · 行为证据进阶"
    assert "待验证" in calibrate_mastery(0.0, "熟练")[1]

    items = [course_item("c1", "Agent 框架课", ["Agent"], dur=60)]
    built = build_profile(items, {}, {"role": "", "my_skills": [],
                                      "target_certs": [],
                                      "self_ratings": {"Agent": "熟练"}},
                          [{"skill": "Agent", "mentions": 5, "share": 0.3}],
                          now=NOW)
    assert built["mastery"]["Agent"] == 0.70
    assert built["evidence_mastery"].get("Agent", 0.0) == 0.0
    assert built["cold_start"] is False
    summary = profile_summary(built)
    agent = next(s for s in summary["skills"] if s["skill"] == "Agent")
    assert agent["self_rating"] == "熟练"
    assert "待验证" in agent["provenance"]


def test_storage_self_rating_persistence():
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            store.set_self_rating("Agent", "熟练")
            store.set_self_rating("Python", "proficient")
            profile = store.get_profile()
            assert profile["self_ratings"] == {"Agent": "熟练",
                                               "Python": "熟练"}
            store.set_self_rating("Agent", "")
            assert "Agent" not in store.get_profile()["self_ratings"]


# ---------- 7. 健康历史 ----------

def test_source_health_history_and_streak():
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            for offset in (2, 1, 0):
                day = (NOW.date() - timedelta(days=offset)).isoformat()
                store.record_source_run("reddit", False, 0, 1200,
                                        error="403", day=day)
            store.record_source_run("rss", True, 20, 300, day=NOW.date().isoformat())
            history = store.source_health_history(days=14)
            assert "reddit" in history and len(history["reddit"]) == 14
            health = {h["source"]: h for h in store.source_health()}
            assert health["reddit"]["failure_streak_days"] == 3
            assert health["reddit"]["success_rate_7d"] == 0.0
            assert health["rss"]["success_rate_7d"] == 1.0


# ---------- 8. Site data / API / CLI / JS parity ----------

def test_site_data_phase_c_fields():
    items = [
        LearningItem(title="远程 Go 后端开发工程师",
                     url="https://www.v2ex.com/t/1", source="jobs",
                     platform="V2EX 酷工作", item_type="job",
                     job_skills=["Backend"], skills=["Backend"],
                     extra={"region": "domestic"}),
        LearningItem(title="Overseas Agent Engineer",
                     url="https://example.com/job2", source="jobs",
                     platform="Remote OK", item_type="job",
                     job_skills=["Agent"], skills=["Agent"],
                     extra={"region": "overseas"}),
        learning_course("mcp-c", "MCP: Build Rich-Context AI Apps",
                        ["Agent"], "Model Context Protocol"),
        LearningItem(title="Qwen3 32B model released",
                     url="https://example.com/qwen3-news", source="rss",
                     platform="News", item_type="news", summary="Qwen3 32B",
                     published_at="2026-12-12T00:00:00+00:00"),
        LearningItem(title="Qwen3 32B model released on GitHub",
                     url="https://example.com/qwen3-gh",
                     source="github_releases", platform="GitHub Releases",
                     item_type="project", summary="Qwen3 32B release",
                     published_at="2026-12-12T00:00:00+00:00"),
    ]
    data = build_site_data(items, profile={"role": "Agent 开发工程师"})
    assert data["radar_regions"]["domestic"]["total"] == 1
    assert data["event_metrics"]["clusters"] >= 1
    assert data["events"]
    assert "cert_recommendations" in data
    assert "weekly" in data and "summary" in data["weekly"]
    assert "health_history" in data
    assert data["review_defaults"]["interval_days"] == [1, 3, 7, 14, 30]
    assert data["course_skill_coverage"]["MCP"]["total"] >= 1
    job_card = next(c for c in data["items"] if c["platform"] == "V2EX 酷工作")
    assert job_card["meta"]["region"] == "domestic"
    course_card = next(c for c in data["items"] if c["item_type"] == "course")
    assert course_card["meta"]["primary_skill"] == "MCP"
    assert "同一事件" in data["brief_markdown"] or "个事件" in data["brief_markdown"]


def test_api_phase_c_endpoints():
    from learn_signal_hub.web.server import create_server
    import threading
    import urllib.request

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "t.db"
        server = create_server(port=0, db_path=db_path)
        store = server.store
        job = LearningItem(title="远程 Go 后端开发工程师",
                           url="https://www.v2ex.com/t/1", source="jobs",
                           platform="V2EX 酷工作", item_type="job",
                           job_skills=["Backend"], skills=["Backend"],
                           extra={"region": "domestic"})
        course = learning_course("agent-c", "Agent 框架课", ["Agent"])
        store.upsert_item(job)
        store.upsert_item(course)
        store.set_profile(role="Agent 开发工程师", my_skills=["Python"],
                          target_certs=["AI-103"],
                          self_ratings={"Agent": "了解"})
        store.set_state(course.id, "completed", True)
        store.record_source_run("reddit", False, 0, 100, error="403")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def get(path):
            with urllib.request.urlopen(base + path, timeout=10) as r:
                return json.loads(r.read().decode("utf-8"))

        def post(path, payload):
            req = urllib.request.Request(
                base + path, data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read().decode("utf-8"))

        try:
            radar = get("/api/radar?region=domestic")
            assert radar["region"] == "domestic" and radar["jobs"] == 1
            review = get("/api/review?due=0")
            assert len(review["review_queue"]) >= 1
            marked = post("/api/review", {"id": course.id,
                                          "result": "remembered"})
            assert marked["review"]["interval_days"] == 3
            weekly = get("/api/weekly")
            assert "weekly" in weekly and "summary" in weekly["weekly"]
            certs = get("/api/certs/recommend")
            assert "cert_recommendations" in certs
            events = get("/api/events")
            assert "events" in events and "metrics" in events
            prof = post("/api/profile", {"role": "Agent 开发工程师",
                                         "my_skills": ["Python"],
                                         "target_certs": ["AI-103"],
                                         "self_ratings": {"Agent": "熟练"}})
            assert prof["profile"]["self_ratings"]["Agent"] == "熟练"
            sources = get("/api/sources")
            reddit = next(s for s in sources["sources"]
                          if s["source"] == "reddit")
            assert reddit["history"] and reddit["failure_streak_days"] >= 1
        finally:
            server.shutdown()
            store.close()


def test_cli_phase_c_commands():
    with tempfile.TemporaryDirectory() as td:
        db = str(Path(td) / "cli.db")
        env_cmd = [sys.executable, "-m", "learn_signal_hub.cli", "--db", db]

        def run(*args):
            out = subprocess.run(env_cmd + list(args), capture_output=True,
                                 text=True, timeout=120,
                                 cwd=str(Path(__file__).resolve().parents[1]))
            assert out.returncode == 0, out.stderr + out.stdout
            return out.stdout

        run("collect", "--sample")
        radar = json.loads(run("radar", "--region", "domestic", "--json"))
        assert radar["region"] == "domestic"
        assert radar["total"] >= 1
        run("profile", "init", "--role", "Agent 开发工程师",
            "--skills", "Python,Java,Prompt", "--target-certs", "AI-103")
        rated = run("profile", "rate", "Agent", "熟练")
        assert "熟练" in rated
        shown = run("profile", "show")
        assert "自评熟练" in shown
        items_out = run("list", "--json")
        assert items_out.strip()
        # 用 API 同款 store 完成一条课程后走 CLI review
        with LearningStore(db) as store:
            courses = store.list_items(item_type="course", limit=1)
            assert courses
            cid = courses[0]["id"]
            store.set_state(cid, "completed", True)
            store.conn.execute(
                "UPDATE items SET review_due_at=? WHERE id=?",
                ("2026-12-13T00:00:00+00:00", cid))
            store.conn.commit()
        review = json.loads(run("review", "--json"))
        assert isinstance(review, list) and len(review) >= 1
        marked = run("review", "mark", cid, "remembered")
        assert "3 天后" in marked or "下次复习" in marked
        certs = json.loads(run("certs", "--recommend", "--json"))
        assert isinstance(certs, list) and certs
        weekly = json.loads(run("weekly", "--json"))
        assert "summary" in weekly and "next_week_plan" in weekly
        assert "radar_movers_up" in weekly


def test_js_phase_c_parity():
    if not shutil.which("node"):
        return
    html = (Path(__file__).resolve().parents[1] /
            "learn_signal_hub/web/public.html").read_text(encoding="utf-8")
    rec = re.search(r"/\* RECOMMEND_CORE_START \*/(.*?)/\* RECOMMEND_CORE_END \*/",
                    html, re.S).group(1)
    route = re.search(r"/\* ROUTE_CORE_START \*/(.*?)/\* ROUTE_CORE_END \*/",
                      html, re.S).group(1)
    js = rec + "\n" + route + r"""
const state={completed:true,completed_at:"2026-12-12T12:00:00.000Z",review:{interval_idx:0,due_at:"",last_at:"",count:0,lapses:0,last_result:""}};
const sched=recReviewSchedule(state, Date.parse("2026-12-13T12:00:00.000Z"));
const nxt=recNextReviewState(state,true,Date.parse("2026-12-13T12:00:00.000Z"));
const forgot=recNextReviewState({completed:true,review:nxt},false,Date.parse("2026-12-13T12:00:00.000Z"));
const calib=recCalibrateMastery(0.5,"熟练");
const kube=routeCoursePrimary({item_type:"course",title:"Kubernetes 官方教程",summary:"Kubernetes 集群",skills:["Backend","DevOps"],extra:{}});
const mcp=routeCoursePrimary({item_type:"course",title:"MCP: Build Rich-Context AI Apps",summary:"Model Context Protocol",skills:["Agent"],extra:{}});
const heat=routeHeatText({share:0.24,delta7:2,domestic_mentions:3,domestic_share:0.18});
console.log(JSON.stringify({due:sched.due,interval:nxt.interval_days,forgot:forgot.interval_days,lapses:forgot.lapses,calib:calib.mastery,prov:calib.provenance,kube,mcp,heat}));
"""
    with tempfile.TemporaryDirectory() as td:
        script = Path(td) / "parity.js"
        script.write_text(js, encoding="utf-8")
        out = subprocess.run(["node", str(script)], capture_output=True,
                             text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["due"] is True
    assert data["interval"] == 3 and data["forgot"] == 1
    assert data["lapses"] == 1
    assert data["calib"] == 0.7
    assert data["prov"] == "自评熟练 · 行为证据进阶"
    assert data["kube"] == "DevOps"
    assert data["mcp"] == "MCP"
    assert "国内 18%" in data["heat"]


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:
            failed += 1
            import traceback
            print(f"FAIL {name}: {exc}")
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
