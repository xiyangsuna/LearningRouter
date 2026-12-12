"""全平台扩展测试：新采集器、技能雷达、证书目录、简报频道、迁移兼容。

可 pytest 运行，也可直接运行本文件（与 CI 规范一致）。
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.collectors import (
    certs, courses, github_releases, huggingface, jobs, mcp_registry, producthunt,
)
from learn_signal_hub.collectors.rss_aggregator import dedup_items, parse_sitemap_news
from learn_signal_hub.models import ITEM_TYPES, LearningItem
from learn_signal_hub.pipeline.daily_brief import render_brief
from learn_signal_hub.pipeline.learning import learning_path
from learn_signal_hub.pipeline.scoring import score_item
from learn_signal_hub.site import build_site_data
from learn_signal_hub.skills import extract_job_skills, job_radar
from learn_signal_hub.storage import LearningStore


def test_hf_daily_papers_parse():
    payload = [{"paper": {"id": "2612.09231", "title": "OmniDiMM: Any-to-Any Modeling",
                          "summary": "Unifies 1D 2D 3D modeling.", "authors": [{"name": "Alice"}],
                          "upvotes": 42, "publishedAt": "2026-12-12T00:00:00Z"}}]
    items = huggingface.parse_daily_papers(payload)
    assert len(items) == 1
    assert items[0].item_type == "paper" and items[0].platform == "Hugging Face"
    assert items[0].url == "https://huggingface.co/papers/2612.09231"
    assert items[0].extra["arxiv_id"] == "2612.09231" and items[0].heat == 42


def test_hf_models_parse():
    payload = [{"id": "Qwen/Qwen4-35B-A3B", "pipeline_tag": "image-text-to-text",
                "likes": 8738, "downloads": 269386, "trendingScore": 2646,
                "lastModified": "2026-12-12T00:00:00Z"}]
    items = huggingface.parse_models(payload)
    assert items[0].item_type == "tool" and "Model" in items[0].tags
    assert items[0].extra["likes"] == 8738 and items[0].heat == 8738


def test_mcp_registry_parse():
    payload = {"servers": [{"server": {"name": "ac.compare/air-conditioners",
                                       "title": "Air Conditioners", "description": "Compare AC units",
                                       "version": "1.2.0", "remotes": [{"type": "streamable-http"}]},
                            "_meta": {"io.modelcontextprotocol.registry/official":
                                      {"publishedAt": "2026-12-01T00:00:00Z",
                                       "updatedAt": "2026-12-10T00:00:00Z", "status": "active"}}}]}
    items = mcp_registry.parse_servers(payload)
    assert items[0].item_type == "tool" and "MCP" in items[0].tags
    assert items[0].extra["server_name"] == "ac.compare/air-conditioners"
    assert items[0].published_at == "2026-12-10T00:00:00Z"  # 用更新时间


def test_producthunt_parse_skips_bad():
    xml = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>ScreenFit</title><link href="https://www.producthunt.com/products/screenfit"/>
      <published>2026-12-12T00:00:00Z</published><summary>AI screenshot tool</summary></entry>
      <entry><title>No Link</title></entry></feed>"""
    items = producthunt.parse_producthunt_feed(xml)
    assert len(items) == 1 and items[0].item_type == "tool"


def test_github_releases_parse():
    xml = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>1.3.3</title><link href="https://github.com/langchain-ai/langgraph/releases/tag/1.3.3"/>
      <updated>2026-12-12T00:00:00Z</updated><content>Bug fixes</content></entry></feed>"""
    items = github_releases.parse_releases_atom(xml, "langchain-ai/langgraph")
    assert items[0].item_type == "project" and items[0].extra["version"] == "1.3.3"
    assert "Release" in items[0].tags and "langchain-ai/langgraph" in items[0].title


def test_courses_parse_and_seed():
    payload = {"modules": [{"title": "Build AI agents with Azure", "url": "https://learn.microsoft.com/x",
                            "duration_in_minutes": 45, "levels": ["beginner"],
                            "products": ["azure"], "summary": "Agents on Azure", "popularity": 0.9}]}
    items = courses.parse_mslearn_catalog(payload)
    assert items[0].item_type == "course" and items[0].extra["duration_minutes"] == 45
    assert items[0].difficulty == "入门"
    seed = courses.seed_items()
    assert len(seed) >= 12 and all(i.extra["curated"] for i in seed)
    assert {i.platform for i in seed} >= {"DeepLearning.AI", "Google Skills", "AWS Skill Builder"}


def test_jobs_parse_and_skill_extraction():
    hn = {"children": [{"id": 1, "text": "Example AI | Senior Agent Engineer | Remote<p>We build LLM agents with RAG, Python and MCP tooling. Java experience a plus.</p>"}]}
    items = jobs.parse_hn_hiring(hn)
    assert items[0].item_type == "job" and "Agent" in items[0].title
    skills = items[0].job_skills
    assert {"Agent", "LLM", "RAG", "Python", "MCP", "Java"} <= set(skills)
    rok = [{"legal": "terms"}, {"position": "AI Engineer", "company": "Acme",
            "url": "https://remoteok.com/remote-jobs/1", "tags": ["python", "llm"],
            "description": "<p>Build RAG pipelines</p>", "date": "2026-12-12T00:00:00Z"}]
    items = jobs.parse_remoteok(rok)
    assert len(items) == 1 and "RAG" in items[0].job_skills  # legal 说明条被跳过
    an = {"data": [{"title": "Java Developer", "company_name": "Beispiel GmbH",
                    "url": "https://www.arbeitnow.com/jobs/1", "tags": ["Java", "Spring"],
                    "description": "Spring Boot services", "created_at": 1765000000}]}
    items = jobs.parse_arbeitnow(an)
    assert items[0].job_skills == ["Java", "Backend"] or "Java" in items[0].job_skills


def test_jobs_strip_double_escaped_html():
    an = {"data": [{"title": "AI Engineer", "company_name": "Acme",
                    "url": "https://www.arbeitnow.com/jobs/9", "tags": ["AI"],
                    "description": "&lt;div class=\"x\"&gt;Build &lt;b&gt;RAG&lt;/b&gt; systems&lt;/div&gt;",
                    "created_at": 1765000000}]}
    items = jobs.parse_arbeitnow(an)
    assert items and "<" not in items[0].summary and "RAG" in items[0].summary


def test_extract_job_skills_word_boundary():
    # "javascript" 不应误触发 Java；中文关键词按子串匹配
    assert "Java" not in extract_job_skills("Frontend role with JavaScript and React")
    assert "Java" in extract_job_skills("Java 后端开发，Spring Boot")
    assert "FDE" in extract_job_skills("Forward Deployed Engineer 驻场交付")
    assert extract_job_skills("") == []


def test_job_radar_aggregation():
    items = jobs.sample_items()
    radar = job_radar(items)
    assert radar and all(r["mentions"] >= 1 for r in radar)
    assert radar == sorted(radar, key=lambda r: (-r["mentions"], r["skill"]))
    assert all(0 < r["share"] <= 1 for r in radar)


def test_cert_catalog_integrity():
    catalog = certs.cert_catalog()
    assert len(catalog) >= 20
    codes = [c["code"] for c in catalog]
    assert len(codes) == len(set(codes)), "证书代码不得重复"
    retired = [c for c in catalog if c["status"] == "retired"]
    assert {c["code"] for c in retired} == {"MLS-C01", "AI-102", "TF-Cert"}
    for c in retired:
        assert c["replaced_by"], "退役证书必须标注替代"
    # 退役证书的现役替代在目录中
    assert {"MLA-C01", "AIF-C01", "AIP-C01", "AI-103", "AI-901"} <= set(codes)
    assert "TCCA-AI" in codes  # 腾讯云 FDE 相关认证
    for c in catalog:
        assert c["official_url"].startswith("https://")
        assert c["skills"] and c["issuer"] and c["level"]


def test_cert_items_and_dedup_same_issuer_page():
    items = certs.sample_items()
    assert len(items) == len(certs.cert_catalog())
    # AI-102（退役）与 AI-103 共用微软证书页 URL，去重不得合并两张不同证书
    deduped = dedup_items(items)
    assert len(deduped) == len(items)
    ai103 = next(i for i in items if i.extra["code"] == "AI-103")
    assert ai103.item_type == "cert" and ai103.extra["status"] == "active"


def test_retired_cert_scores_lower():
    items = certs.sample_items()
    active = next(i for i in items if i.extra["code"] == "AI-103")
    retired = next(i for i in items if i.extra["code"] == "AI-102")
    assert score_item(retired, ["AI"]) < score_item(active, ["AI"])


def test_item_model_derives_type_and_platform():
    item = LearningItem(title="t", url="https://example.com", source="arxiv", source_type="paper")
    assert item.item_type == "paper" and item.platform == "arXiv"
    assert item.item_type in ITEM_TYPES
    old = LearningItem.from_dict({"title": "旧数据", "url": "https://example.com",
                                  "source": "github", "source_type": "project"})
    assert old.item_type == "project" and old.platform == "GitHub" and old.skills == []


def test_sitemap_news_parse():
    xml = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://www.anthropic.com/news/claude-4</loc><lastmod>2026-12-12</lastmod></url>
      <url><loc>https://www.anthropic.com/company</loc></url></urlset>"""
    items = parse_sitemap_news(xml, "Anthropic 官方动态", platform="Anthropic")
    assert len(items) == 1 and items[0].item_type == "news"  # 只保留 /news/ 路径


def test_brief_has_channel_sections():
    from learn_signal_hub.collectors import collect_all
    items, _ = collect_all(sample=True)
    brief = render_brief(items, ["AI", "Agent"], top_n=5)
    for heading in ("## 今日资讯", "## 今日论文", "## 今日项目", "## 岗位技能雷达",
                    "## 课程与证书动态", "## 学习卡片"):
        assert heading in brief, heading
    assert "次提及" in brief


def test_learning_path_excludes_jobs_and_certs():
    from learn_signal_hub.collectors import collect_all
    items, _ = collect_all(sample=True)
    path = learning_path(items)
    assert path
    job_urls = {i.url for i in items if i.item_type in ("job", "cert")}
    assert not ({step["url"] for step in path} & job_urls)


def test_site_data_channels_radar_certs():
    from learn_signal_hub.collectors import collect_all
    items, _ = collect_all(sample=True)
    data = build_site_data(items, interests=["AI"], errors={"rss": "boom"})
    assert {c["item_type"] for c in data["channels"]} == set(ITEM_TYPES)
    assert all(c["count"] > 0 for c in data["channels"])
    assert data["job_radar"] and len(data["certs"]) == len(certs.cert_catalog())
    assert data["courses"] and data["source_health"]
    rss_health = next(h for h in data["source_health"] if h["source"] == "rss")
    assert rss_health["degraded"] and rss_health["error"] == "boom"
    card = data["items"][0]
    assert {"platform", "item_type", "skills", "job_skills", "meta"} <= set(card)
    assert "extra" not in card  # 私人状态不进公网卡片


def test_storage_migration_old_db():
    """旧版数据库（无新列）打开后自动迁移且可读写新字段。"""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "old.db"
        conn = sqlite3.connect(db)
        # 旧版（全平台扩展前）真实 schema：无 platform/item_type/skills 列
        conn.execute("""CREATE TABLE items (id TEXT PRIMARY KEY, normalized_url TEXT UNIQUE,
            title TEXT NOT NULL, url TEXT NOT NULL, source TEXT, source_type TEXT,
            summary TEXT, author TEXT, tags_json TEXT DEFAULT '[]', published_at TEXT,
            heat REAL DEFAULT 0, extra_json TEXT DEFAULT '{}',
            favorite INTEGER DEFAULT 0, read INTEGER DEFAULT 0,
            feedback INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT)""")
        conn.execute("INSERT INTO items (id, normalized_url, title, url, source, source_type,"
                     " summary, author, tags_json, published_at, heat, extra_json,"
                     " created_at, updated_at) VALUES ('x','https://e.com','旧条目','https://e.com',"
                     "'github','project','s','','[\"AI\"]','2026-01-01',1,'{}','','')")
        conn.commit(); conn.close()
        store = LearningStore(db)
        rows = store.list_items()
        assert rows and rows[0]["item_type"] == "project" and rows[0]["platform"] == "GitHub"
        job = jobs.sample_items()[0]
        store.upsert_items([job])
        assert store.list_items(item_type="job")
        assert store.job_radar()
        store.upsert_items(certs.sample_items())
        assert len(store.list_items(item_type="cert", limit=100)) == len(certs.cert_catalog())
        store.record_source_health("jobs", True, 4)
        assert store.source_health()[0]["healthy"] is True
        store.close()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
