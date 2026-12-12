"""Phase B 测试：课程增量发现、模型目录、存活检查、备考映射、雷达趋势/差距。

可 pytest 运行，也可直接运行本文件（与 CI 规范一致）。全部离线，不联网。
"""
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.collectors import certs, courses, models_catalog
from learn_signal_hub.liveness import (annotate_liveness, check_urls,
                                       render_cert_liveness_report)
from learn_signal_hub.models import LearningItem
from learn_signal_hub.pipeline.daily_brief import render_brief
from learn_signal_hub.pipeline.learning import learning_path
from learn_signal_hub.site import build_site_data
from learn_signal_hub.skills import (enriched_radar, extract_job_skills,
                                     extract_non_skill_requirements, job_radar,
                                     radar_non_skill, radar_trend, skill_gap)
from learn_signal_hub.storage import LearningStore


def _job(title, skills, day, summary=""):
    item = LearningItem(title=title, url=f"https://example.com/{title}",
                        source="jobs", source_type="job", summary=summary,
                        published_at=day.isoformat() + "T00:00:00Z",
                        job_skills=list(skills))
    item.item_type = "job"
    return item


# ---------- 课程增量发现 ----------

def test_sitemap_courses_parse():
    items = courses.parse_sitemap_courses(courses.SAMPLE_SITEMAP)
    assert len(items) == 2  # /the-batch/ 不是课程，被过滤
    assert items[0].title == "AI Agents in LangGraph"  # lastmod 新的在前
    assert items[0].platform == "DeepLearning.AI" and items[0].item_type == "course"
    assert items[0].extra["discovery"] == "sitemap" and items[0].extra["free"] is True
    assert items[0].extra["liveness_status"] == "unknown"
    assert items[1].title == "Evaluating and Improving Agentic Applications"


def test_humanize_slug():
    assert courses.humanize_slug("rag-with-llm-apis") == "RAG with LLM APIs"
    assert courses.humanize_slug("ai-agents-in-langgraph") == "AI Agents in LangGraph"
    assert courses.humanize_slug("") == ""


def test_google_catalog_parse():
    items = courses.parse_google_catalog(courses.SAMPLE_GOOGLE_CATALOG)
    assert len(items) == 1  # Kubernetes 课非 AI 相关被过滤
    item = items[0]
    assert item.title == "Introduction to Generative AI"
    assert item.url == "https://www.skills.google/course_templates/536"
    assert item.extra["duration_minutes"] == 45 and item.difficulty == "入门"
    assert item.platform == "Google Skills"


def test_courses_sample_covers_platforms_and_count():
    items = courses.sample_items()
    platforms = {i.platform for i in items}
    assert {"Microsoft Learn", "DeepLearning.AI", "Google Skills"} <= platforms
    assert len(items) >= 24  # 种子 25 + 样例发现，去重后仍 ≥24
    assert all(i.extra.get("liveness_status") == "unknown" for i in items)


# ---------- 模型目录 ----------

def test_openrouter_parse_pricing():
    items = models_catalog.parse_openrouter(models_catalog.SAMPLE_OPENROUTER)
    assert len(items) == 2
    first = items[0]  # created 新的在前
    assert first.item_type == "tool" and first.platform == "OpenRouter"
    assert first.extra["context_length"] == 1050000
    assert first.extra["price_prompt_per_1m"] == 8.0
    assert first.extra["price_completion_per_1m"] == 40.0
    assert first.extra["local_runnable"] is False
    free = items[1]
    assert free.extra["price_prompt_per_1m"] == 0.0


def test_ollama_parse_cards():
    items = models_catalog.parse_ollama_library(models_catalog.SAMPLE_OLLAMA)
    assert [i.extra["model_id"] for i in items] == ["llama3.1", "qwen3"]  # 按拉取数降序
    llama = items[0]
    assert llama.extra["pulls"] == 121_800_000
    assert llama.extra["sizes"] == ["8b", "70b", "405b"]  # 不串下一张卡的规模
    assert llama.extra["local_runnable"] is True
    assert "state-of-the-art" in llama.summary and "121.8M" not in llama.summary.split("规模")[0]


# ---------- 存活检查 ----------

def _fake_checker(mapping):
    def check(url, timeout=8):
        status = mapping.get(url, "unknown")
        return {"status": status, "http_status": 200 if status == "alive" else 404 if status == "dead" else 403,
                "final_url": url, "redirected": False,
                "checked_at": "2026-12-12T00:00:00+00:00", "error": ""}
    return check


def test_check_urls_cap_and_dedup():
    calls = []
    def counting(url, timeout=8):
        calls.append(url)
        return _fake_checker({})(url, timeout)
    results = check_urls(["https://a.com", "https://a.com", "https://b.com", "https://c.com"],
                         cap=2, delay=0, checker=counting)
    assert len(results) == 2 and calls == ["https://a.com", "https://b.com"]


def test_annotate_liveness_marks_dead():
    alive = LearningItem(title="活课", url="https://a.com", source="courses",
                         source_type="course")
    dead = LearningItem(title="死课", url="https://b.com", source="courses",
                        source_type="course")
    news = LearningItem(title="资讯", url="https://c.com", source="rss")
    counts = annotate_liveness([alive, dead, news], delay=0,
                               checker=_fake_checker({"https://a.com": "alive",
                                                      "https://b.com": "dead"}))
    assert counts == {"checked": 2, "alive": 1, "dead": 1, "unknown": 0}
    assert dead.extra["liveness_status"] == "dead"
    assert "liveness_status" not in news.extra  # 只查课程/证书


def test_dead_course_excluded_from_path():
    alive = LearningItem(title="活课 Agent 入门", url="https://a.com", source="courses",
                         source_type="course", tags=["Course", "Agent"])
    dead = LearningItem(title="死课 Agent 进阶", url="https://b.com", source="courses",
                        source_type="course", tags=["Course", "Agent"])
    dead.extra["liveness_status"] = "dead"
    path = learning_path([alive, dead])
    assert [s["title"] for s in path] == ["活课 Agent 入门"]


def test_cert_liveness_report():
    catalog = certs.cert_catalog()
    results = {c["official_url"]: {"status": "alive", "http_status": 200,
                                   "final_url": c["official_url"], "redirected": False,
                                   "checked_at": "2026-12-12T00:00:00+00:00", "error": ""}
               for c in catalog}
    dead_url = catalog[0]["official_url"]
    results[dead_url] = {"status": "dead", "http_status": 404, "final_url": dead_url,
                         "redirected": False, "checked_at": "2026-12-12T00:00:00+00:00",
                         "error": "HTTP 404"}
    report = render_cert_liveness_report(catalog, results)
    assert "失效 1" in report and "需要处理：失效链接" in report
    assert catalog[0]["code"] in report and "| 证书 | 代码 | 状态 |" in report


# ---------- 备考映射 ----------

def test_prep_mapping_integrity():
    seed_urls = {s["url"] for s in courses.COURSE_SEEDS}
    seed_titles = {s["title"] for s in courses.COURSE_SEEDS}
    for code, titles in certs.PREP_MAP.items():
        for title in titles:
            assert title in seed_titles, f"{code} 的备考引用 {title} 不在课程种子里"
    catalog = certs.cert_catalog()
    for cert in catalog:
        prep = cert["prep_courses"]
        assert prep, f"{cert['code']} 缺备考映射"
        for course in prep:
            assert course["url"] in seed_urls, f"{cert['code']} 引用了不存在的课程 {course['title']}"
    ai103 = next(c for c in catalog if c["code"] == "AI-103")
    assert any("AI-103" in p["title"] for p in ai103["prep_courses"])
    retired = next(c for c in catalog if c["code"] == "AI-102")
    assert retired["prep_courses"]  # 退役证书也给替代备考


def test_brief_has_prep_and_gap_lines():
    from learn_signal_hub.collectors import collect_all
    items, _ = collect_all(sample=True)
    brief = render_brief(items, ["AI", "Agent"], top_n=3, my_skills=["Python"])
    assert "备考：" in brief
    assert "我的技能差距" in brief


# ---------- 雷达：非技能桶 / 趋势 / 差距 ----------

def test_english_not_in_skill_radar():
    assert "English" not in extract_job_skills("Fluent English required, Python role")
    assert extract_non_skill_requirements("Fluent English required") == ["English"]
    today = date(2026, 12, 12)
    items = [_job("AI Engineer", ["Python"], today, summary="English communication required"),
             _job("Agent Engineer", ["Agent"], today, summary="Fluent English")]
    radar = job_radar(items)
    assert all(r["skill"] != "English" for r in radar)
    non_skill = radar_non_skill(items)
    assert non_skill and non_skill[0]["skill"] == "English" and non_skill[0]["mentions"] == 2


def test_radar_trend_and_delta():
    today = date(2026, 12, 12)
    items = [
        _job("j1", ["Agent"], today - timedelta(days=1)),
        _job("j2", ["Agent"], today - timedelta(days=2)),
        _job("j3", ["Agent"], today - timedelta(days=10)),
        _job("j4", ["Python"], today - timedelta(days=3)),
        _job("j5", ["Agent"], today - timedelta(days=30)),  # 窗口外，不进趋势
    ]
    trend = radar_trend(items, days=14, today=today)
    assert len(trend["days"]) == 14
    assert sum(trend["skills"]["Agent"]) == 3
    assert trend["delta7"]["Agent"] == 1  # 近7天 2 - 前7天 1
    assert trend["skills"]["Python"][-4] == 1


def test_skill_gap_and_enriched_radar():
    today = date(2026, 12, 12)
    items = [_job("j1", ["Agent", "Python"], today),
             _job("j2", ["Agent", "RAG"], today),
             _job("j3", ["Python"], today)]
    gaps = skill_gap(items, ["Python"])
    assert [g["skill"] for g in gaps] == ["Agent", "RAG"]
    assert gaps[0]["share"] == round(2 / 3, 3)
    assert skill_gap(items, []) == []  # 没声明技能就不算差距
    rows = enriched_radar(items, my_skills=["Python"])
    agent = next(r for r in rows if r["skill"] == "Agent")
    assert agent["gap"] is True and len(agent["trend"]) == 14
    python = next(r for r in rows if r["skill"] == "Python")
    assert python["gap"] is False


def test_path_gap_boost_and_annotation():
    today = date(2026, 12, 12)
    plain = LearningItem(title="普通入门课", url="https://a.com", source="courses",
                         source_type="course", tags=["Course", "Python"], heat=100)
    gap_course = LearningItem(title="Agent 差距课", url="https://b.com", source="courses",
                              source_type="course", tags=["Course", "Agent"], heat=100)
    gap_course.skills = ["Agent"]
    path = learning_path([plain, gap_course], gap_skills=["Agent"])
    step = next(s for s in path if s["title"] == "Agent 差距课")
    assert step["gap_skills"] == ["Agent"]
    plain_step = next(s for s in path if s["title"] == "普通入门课")
    assert step["score"] > plain_step["score"]


def test_storage_trend_backfill_and_extra_update():
    today = date.today()
    with tempfile.TemporaryDirectory() as tmp:
        store = LearningStore(Path(tmp) / "t.db")
        store.upsert_items([_job("j1", ["Agent"], today - timedelta(days=1)),
                            _job("j2", ["Agent", "RAG"], today - timedelta(days=9))])
        written = store.backfill_job_signals()
        assert written >= 2
        trend = store.job_radar_trend(days=14)
        assert sum(trend["skills"]["Agent"]) == 2
        assert trend["delta7"]["Agent"] == 0  # 近7天1 - 前7天1
        item_id = store.list_items(item_type="job")[0]["id"]
        assert store.update_item_extra(item_id, {"liveness_status": "alive"})
        assert store.get(item_id)["extra"]["liveness_status"] == "alive"
        store.close()


# ---------- 站点数据新字段 ----------

def test_site_data_phase_b_fields():
    from learn_signal_hub.collectors import collect_all
    items, _ = collect_all(sample=True)
    data = build_site_data(items, interests=["AI"], my_skills=["Python"])
    assert data["skill_gap"] and all(g["skill"] != "Python" for g in data["skill_gap"])
    assert "radar_non_skill" in data and data["my_skills"] == ["Python"]
    assert data["job_radar"] and "trend" in data["job_radar"][0]
    cert = data["certs"][0]
    assert cert["prep_courses"] and cert["liveness"]["status"] == "unknown"
    course = data["courses"][0]
    assert "liveness_status" in course["meta"]
    model = next((c for c in data["items"] if c["meta"].get("model_kind") == "ollama"), None)
    assert model and model["meta"]["local_runnable"] is True
    assert any(s.get("gap_skills") for s in data["path"]) or data["path"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
