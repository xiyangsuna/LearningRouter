"""个性化推荐测试（v1.3）：掌握度推断、推荐分量、理由、冷启动、状态迁移、JS 对齐。

全部离线；JS/Python parity 在 node 可用时真跑 JS 核心比对 Top 5。
"""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.cli import main as cli_main
from learn_signal_hub.models import LearningItem
from learn_signal_hub.pipeline.daily_brief import render_brief
from learn_signal_hub.pipeline.learning import learning_path
from learn_signal_hub.pipeline.recommend import (WEIGHTS, band_of, build_profile,
                                                cert_progress, continue_learning,
                                                profile_summary, recommend_bundle,
                                                recommend_items, review_reminders)
from learn_signal_hub.site import build_site_data
from learn_signal_hub.storage import LearningStore
from learn_signal_hub.web.server import create_server

NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)


def _item(title, skills, item_type="course", difficulty="", days_ago=1,
          score=0.8, source="courses", platform="TestPlat", summary=""):
    item = LearningItem(
        title=title, url=f"https://example.com/{title.replace(' ', '-')}",
        source=source, source_type=item_type, summary=summary or title,
        tags=list(skills), skills=list(skills),
        published_at=(NOW - timedelta(days=days_ago)).isoformat())
    item.item_type = item_type
    if difficulty:
        item.extra["difficulty_label"] = difficulty
    return item


def _job(title, skills):
    item = _item(title, skills, item_type="job", source="jobs", platform="Jobs")
    item.job_skills = list(skills)
    return item


def _state(**kw):
    base = {"favorite": False, "read": False, "completed": False, "skipped": False,
            "feedback": 0, "favorite_at": "", "read_at": "", "completed_at": "",
            "skipped_at": "", "updated_at": NOW.isoformat()}
    base.update(kw)
    return base


# ---------- 掌握度推断 ----------

def test_mastery_completed_stronger_than_read_favorite_not_mastery():
    done = _item("RAG 入门课", ["RAG"], difficulty="入门")
    read = _item("Agent 文章", ["Agent"], item_type="news", source="rss")
    fav = _item("Eval 文章", ["Eval"], item_type="news", source="rss")
    states = {done.id: _state(completed=True, read=True, completed_at=NOW.isoformat()),
              read.id: _state(read=True, read_at=NOW.isoformat()),
              fav.id: _state(favorite=True, favorite_at=NOW.isoformat())}
    built = build_profile([done, read, fav], states, {}, now=NOW)
    assert built["mastery"]["RAG"] > built["mastery"]["Agent"] > 0
    assert built["mastery"].get("Eval", 0) == 0  # 收藏只算兴趣，不算掌握
    assert built["interest"]["Eval"] > 0
    assert built["counts"] == {"favorites": 1, "read": 1, "completed": 1, "skipped": 0}


def test_mastery_decay_and_bands():
    old = _item("旧 RAG 课", ["RAG"], difficulty="入门")
    fresh = _item("新 RAG 课", ["RAG"], difficulty="入门")
    states = {old.id: _state(completed=True, completed_at=(NOW - timedelta(days=180)).isoformat()),
              fresh.id: _state(completed=True, completed_at=NOW.isoformat())}
    built = build_profile([old, fresh], states, {}, now=NOW)
    only_old = build_profile([old], {old.id: states[old.id]}, {}, now=NOW)
    assert built["mastery"]["RAG"] > only_old["mastery"]["RAG"]
    assert band_of(0.1) == 0 and band_of(0.2) == 1 and band_of(0.5) == 2 and band_of(0.9) == 3
    explicit = build_profile([], {}, {"my_skills": ["Python"]}, now=NOW)
    assert explicit["mastery"]["Python"] == 0.6
    assert profile_summary(explicit)["skills"][0]["band"] == "进阶"


def test_completed_course_unlocks_next_band():
    intro = _item("RAG 入门课", ["RAG"], difficulty="入门")
    mid = _item("RAG 进阶实战", ["RAG"], difficulty="进阶")
    hard = _item("RAG 高级研究", ["RAG"], difficulty="高级")
    recs = recommend_items([intro, mid, hard], {}, {}, now=NOW)
    assert recs[0]["title"] == "RAG 入门课"  # 未接触先入门
    states = {intro.id: _state(completed=True, completed_at=NOW.isoformat())}
    recs = recommend_items([intro, mid, hard], states, {}, now=NOW)
    assert recs[0]["title"] == "RAG 进阶实战"  # 学完入门解锁进阶
    assert any("后的下一步" in r for r in recs[0]["reasons"])
    assert all(r["id"] != intro.id for r in recs)  # 学完的不再推荐


def test_too_easy_penalty_for_mastered_skill():
    easy = _item("Python 入门", ["Python"], difficulty="入门")
    hard = _item("Python 高级", ["Python"], difficulty="高级")
    profile = {"my_skills": ["Python"]}
    # 再学完两门进阶课把 Python 推到熟练
    done1 = _item("Python 进阶一", ["Python"], difficulty="进阶")
    done2 = _item("Python 进阶二", ["Python"], difficulty="进阶")
    states = {d.id: _state(completed=True, completed_at=NOW.isoformat())
              for d in (done1, done2)}
    recs = recommend_items([easy, hard, done1, done2], states, profile, now=NOW)
    easy_rec = next(r for r in recs if r["title"] == "Python 入门")
    assert easy_rec["penalties"].get("too_easy")
    assert recs[0]["title"] == "Python 高级"


# ---------- 推荐分量 ----------

def test_gap_fit_and_reason():
    job1, job2 = _job("j1", ["Agent"]), _job("j2", ["Agent", "Python"])
    agent_course = _item("Agent 入门课", ["Agent"], difficulty="入门")
    other = _item("Mobile 入门", ["Mobile"], difficulty="入门")
    recs = recommend_items([job1, job2, agent_course, other], {},
                           {"my_skills": ["Python"]}, now=NOW)
    assert recs[0]["title"] == "Agent 入门课"
    assert any("补你的 Agent 差距（市场 100%）" in r for r in recs[0]["reasons"])
    assert recs[0]["components"]["gap"] > 0.5


def test_interest_fit_from_favorites():
    fav1 = _item("RAG 笔记一", ["RAG"], item_type="news", source="rss")
    fav2 = _item("RAG 笔记二", ["RAG"], item_type="news", source="rss")
    rag_new = _item("RAG 新文章", ["RAG"], item_type="news", source="rss", difficulty="入门")
    java_new = _item("Java 新文章", ["Java"], item_type="news", source="rss", difficulty="入门")
    states = {f.id: _state(favorite=True, favorite_at=NOW.isoformat()) for f in (fav1, fav2)}
    recs = recommend_items([fav1, fav2, rag_new, java_new], states, {}, now=NOW)
    rag_rec = next(r for r in recs if r["title"] == "RAG 新文章")
    assert any("你收藏过 2 条 RAG 内容" in r for r in rag_rec["reasons"])
    assert rag_rec["components"]["interest"] > 0.5


def test_skip_similar_penalty_and_exclusion():
    skipped = _item("RAG 营销文", ["RAG"], item_type="news", source="rss")
    similar = _item("RAG 另一篇", ["RAG"], item_type="news", source="rss", difficulty="入门")
    other = _item("Agent 入门课", ["Agent"], difficulty="入门")
    states = {skipped.id: _state(skipped=True, skipped_at=NOW.isoformat())}
    recs = recommend_items([skipped, similar, other], states, {}, now=NOW)
    assert all(r["id"] != skipped.id for r in recs)
    sim = next(r for r in recs if r["title"] == "RAG 另一篇")
    assert sim["penalties"].get("skip_similar") == 0.22
    assert any("与你跳过的内容相似" in r for r in sim["reasons"])


def test_read_and_completed_excluded_diversity():
    read = _item("已读 RAG", ["RAG"], difficulty="入门")
    items = [read] + [_item(f"RAG 课 {n}", ["RAG"], difficulty="入门", source="courses")
                      for n in range(4)] + \
            [_item("Agent 课", ["Agent"], difficulty="入门", source="other", platform="Other")]
    states = {read.id: _state(read=True, read_at=NOW.isoformat())}
    recs = recommend_items(items, states, {}, top_n=4, now=NOW)
    assert all(r["id"] != read.id for r in recs)
    assert any(r["penalties"].get("diversity") for r in recs[1:])
    assert any(r["title"] == "Agent 课" for r in recs)  # 多样性让异源条目进榜


def test_cert_fit_and_progress():
    prep = _item("AI-103 备考课", ["AI"], difficulty="入门")
    prep2 = _item("AI-103 备考课二", ["AI"], difficulty="进阶")
    cert = _item("Azure AI Engineer（AI-103）", ["AI"], item_type="cert", source="certs")
    cert.extra.update({"code": "AI-103", "cert_skills": ["AI"],
                       "prep_courses": [{"title": prep.title, "url": prep.url},
                                        {"title": prep2.title, "url": prep2.url}]})
    profile = {"target_certs": ["AI-103"]}
    recs = recommend_items([prep, prep2, cert], {}, profile, now=NOW)
    assert recs[0]["components"]["cert"] == 1.0
    assert any("AI-103 备考映射课程" in r for r in recs[0]["reasons"])
    states = {prep.id: _state(completed=True, completed_at=NOW.isoformat())}
    progress = cert_progress([prep, prep2, cert], states, profile)
    assert progress[0]["label"] == "AI-103 备考进度 1/2"
    assert progress[0]["next"]["title"] == prep2.title


def test_path_fit_and_continue_learning():
    first = _item("第一步", ["Agent"], difficulty="入门")
    second = _item("第二步", ["Agent"], difficulty="进阶")
    path = [{"id": first.id}, {"id": second.id}]
    recs = recommend_items([first, second], {}, {}, path=path, now=NOW)
    assert recs[0]["id"] == first.id
    assert any("学习路径下一步（第 1 步）" in r for r in recs[0]["reasons"])
    states = {first.id: _state(completed=True, completed_at=NOW.isoformat())}
    cont = continue_learning([first, second], states, {}, path=path)
    assert cont[0]["id"] == second.id
    fav = _item("收藏的文章", ["RAG"], item_type="news", source="rss")
    states[fav.id] = _state(favorite=True, favorite_at=NOW.isoformat())
    cont = continue_learning([first, second, fav], states, {}, path=path)
    assert any(c["id"] == fav.id and c["reason"] == "你收藏了还没看" for c in cont)


def test_cold_start_labeling():
    job = _job("j1", ["Agent"])
    course = _item("Agent 入门课", ["Agent"], difficulty="入门")
    bundle = recommend_bundle([job, course], {}, {}, now=NOW)
    assert bundle["cold_start"] is True
    assert any("冷启动推荐" in r for r in bundle["recommendations"][0]["reasons"])
    warm = recommend_bundle([job, course], {}, {"my_skills": ["Python"]}, now=NOW)
    assert warm["cold_start"] is False


def test_review_reminders():
    stale_fav = _item("放了很久的收藏", ["RAG"], item_type="news", source="rss")
    old_done = _item("学完很久的课", ["Agent"], difficulty="入门")
    fresh_fav = _item("刚收藏的", ["AI"], item_type="news", source="rss")
    states = {
        stale_fav.id: _state(favorite=True,
                             favorite_at=(NOW - timedelta(days=10)).isoformat()),
        old_done.id: _state(completed=True,
                            completed_at=(NOW - timedelta(days=20)).isoformat()),
        fresh_fav.id: _state(favorite=True, favorite_at=NOW.isoformat()),
    }
    reminders = review_reminders([stale_fav, old_done, fresh_fav], states, now=NOW)
    kinds = {r["id"]: r["kind"] for r in reminders}
    assert kinds[stale_fav.id] == "favorite_stale"
    assert kinds[old_done.id] == "srs_due"  # v1.5：学完进入 SRS 阶梯，到期进今日复习
    assert fresh_fav.id not in kinds


def test_reasons_always_present_and_components_bounded():
    items = [_item(f"条目 {n}", ["AI"], difficulty="入门", days_ago=n) for n in range(5)]
    recs = recommend_items(items, {}, {"role": "Agent 开发工程师"}, now=NOW)
    for rec in recs:
        assert rec["reasons"]
        assert all(0 <= v <= 1 for v in rec["components"].values())
        assert 0 <= rec["score"] <= 1


# ---------- 存储：状态/画像/迁移/导入导出 ----------

def test_state_storage_timestamps_and_profile():
    with tempfile.TemporaryDirectory() as tmp:
        store = LearningStore(Path(tmp) / "t.db")
        item = _item("RAG 课", ["RAG"])
        store.upsert_item(item)
        assert store.set_state(item.id, "completed", True)
        row = store.get(item.id)
        assert row["completed"] is True and row["read"] is True  # 学完自动已读
        assert row["completed_at"] and row["state"]["completed"] is True
        assert store.set_state(item.id, "skipped", True)
        assert store.get(item.id)["favorite"] is False  # 不感兴趣取消收藏
        assert store.find_item_ref(item.url)["id"] == item.id
        saved = store.set_profile(role="Agent 开发工程师", my_skills=["Python"],
                                  target_certs=["AI-103"], onboarded=True)
        assert saved["role"] == "Agent 开发工程师"
        assert store.get_profile()["target_certs"] == ["AI-103"]
        exported = store.export_state()
        assert exported["states"] and exported["profile"]["role"] == "Agent 开发工程师"
        store.set_state(item.id, "completed", False)
        result = store.import_state(exported)
        assert result["applied"] == 1 and store.get(item.id)["completed"] is True
        store.close()


def test_state_migration_old_db():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "old.db"
        conn = sqlite3.connect(db)
        conn.execute("""CREATE TABLE items (
            id TEXT PRIMARY KEY, normalized_url TEXT UNIQUE,
            title TEXT NOT NULL, url TEXT NOT NULL,
            source TEXT, source_type TEXT, summary TEXT, author TEXT,
            tags_json TEXT DEFAULT '[]', published_at TEXT,
            heat REAL DEFAULT 0, extra_json TEXT DEFAULT '{}',
            favorite INTEGER DEFAULT 0, read INTEGER DEFAULT 0,
            feedback INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT)""")
        conn.execute("INSERT INTO items (id, normalized_url, title, url, source, "
                     "source_type, favorite, read, created_at, updated_at) VALUES "
                     "('old1', 'https://example.com/old', '旧收藏', "
                     "'https://example.com/old', 'rss', 'article', 1, 1, "
                     "'2026-12-01T00:00:00+00:00', '2026-12-02T00:00:00+00:00')")
        conn.commit(); conn.close()
        store = LearningStore(db)  # 打开即迁移
        row = store.get("old1")
        assert row["favorite"] is True and row["completed"] is False
        assert row["favorite_at"] == "2026-12-02T00:00:00+00:00"  # 时间戳回填
        assert store.set_state("old1", "completed", True)
        assert store.stats()["completed"] == 1
        store.close()


# ---------- 简报 / 站点数据 / 路径 ----------

def test_brief_has_personalized_sections():
    course = _item("RAG 入门课", ["RAG"], difficulty="入门")
    job = _job("j1", ["RAG"])
    states = {course.id: _state(favorite=True,
                                favorite_at=(NOW - timedelta(days=9)).isoformat())}
    brief = render_brief([course, job], ["AI"], today="2026-12-12",
                         profile={"my_skills": ["Python"]}, state_map=states)
    assert "## 今日为你推荐" in brief
    assert "补你的 RAG 差距" in brief
    assert "## 今日复习" in brief and "天了还没看" in brief


def test_site_data_profile_defaults_and_recommend_config():
    data = build_site_data([_item("RAG 课", ["RAG"])],
                           profile={"role": "", "my_skills": ["Python"],
                                    "target_certs": ["AI-103"]})
    assert data["profile_defaults"]["my_skills"] == ["Python"]
    assert data["profile_defaults"]["target_certs"] == ["AI-103"]
    assert data["recommendation_config"]["weights"] == WEIGHTS
    assert "今日为你推荐" in data["brief_markdown"]
    # v1.6：站点构建时重打标，类型先验会补 Course；实质技能仍须含 RAG
    assert "RAG" in data["items"][0]["skills"]
    assert set(data["items"][0]["skills"]) <= {"RAG", "Course"}
    assert data["items"][0]["difficulty"]


def test_path_excludes_completed():
    first = _item("第一步", ["Agent"], difficulty="入门")
    second = _item("第二步", ["Agent"], difficulty="进阶")
    states = {first.id: _state(completed=True, completed_at=NOW.isoformat())}
    path = learning_path([first, second], state_map=states)
    assert [s["title"] for s in path] == ["第二步"]
    assert path[0]["skills"] == ["Agent"]


# ---------- CLI / API ----------

def test_cli_profile_state_recommend(capsys=None):
    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "t.db")
        assert cli_main(["--db", db, "collect", "--sample"]) == 0
        assert cli_main(["--db", db, "profile", "init", "--role", "Agent 开发工程师",
                         "--skills", "Python,Java", "--target-certs", "AI-103"]) == 0
        assert cli_main(["--db", db, "profile", "show"]) == 0
        with LearningStore(db) as store:
            rows = store.list_items(item_type="course", limit=3)
        assert rows
        assert cli_main(["--db", db, "state", "mark", rows[0]["id"], "completed"]) == 0
        assert cli_main(["--db", db, "state", "mark", rows[0]["url"], "favorite"]) == 0
        assert cli_main(["--db", db, "state", "list"]) == 0
        out = Path(tmp) / "state.json"
        assert cli_main(["--db", db, "state", "export", "--output", str(out)]) == 0
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["profile"]["role"] == "Agent 开发工程师"
        assert cli_main(["--db", db, "recommend", "--explain"]) == 0
        assert cli_main(["--db", db, "recommend", "--json"]) == 0
        assert cli_main(["--db", db, "state", "mark", "不存在的-id", "read"]) == 2


def _request(base, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.read().decode("utf-8")


def test_api_recommend_profile_state():
    with tempfile.TemporaryDirectory() as tmp:
        server = create_server("127.0.0.1", 0, Path(tmp) / "web.db", seed_sample=True)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            _, body = _request(base, "/api/profile", {"role": "Agent 开发工程师",
                                                      "my_skills": ["Python"],
                                                      "target_certs": ["AI-103"]})
            assert json.loads(body)["profile"]["role"] == "Agent 开发工程师"
            _, body = _request(base, "/api/profile")
            profile = json.loads(body)
            assert profile["profile"]["my_skills"] == ["Python"]
            assert "skills" in profile and "counts" in profile
            _, body = _request(base, "/api/recommend?top_n=3")
            bundle = json.loads(body)
            assert bundle["recommendations"] and bundle["recommendations"][0]["reasons"]
            assert "continue_learning" in bundle and "cert_progress" in bundle
            item_id = bundle["recommendations"][0]["id"]
            _, body = _request(base, "/api/state",
                               {"id": item_id, "state": "completed", "value": True})
            assert json.loads(body)["completed"] is True
            _, body = _request(base, "/api/recommend?top_n=10")
            assert all(r["id"] != item_id for r in json.loads(body)["recommendations"])
            _, body = _request(base, "/api/state/export")
            exported = json.loads(body)
            assert any(s["id"] == item_id and s["completed"] for s in exported["states"])
            _, body = _request(base, "/api/state/import", exported)
            assert json.loads(body)["applied"] >= 1
        finally:
            server.shutdown()
            server.server_close()


# ---------- JS / Python parity ----------

def _parity_fixture():
    now = NOW
    items = [
        {"id": "a1", "title": "RAG 入门课", "url": "https://example.com/a1",
         "source": "courses", "platform": "TestPlat", "item_type": "course",
         "difficulty": "入门", "skills": ["RAG"], "tags": ["RAG", "Course"],
         "score": 0.9, "heat": 100, "published_at": "2026-12-11T00:00:00Z", "meta": {}},
        {"id": "a2", "title": "RAG 进阶实战", "url": "https://example.com/a2",
         "source": "courses", "platform": "TestPlat", "item_type": "course",
         "difficulty": "进阶", "skills": ["RAG"], "tags": ["RAG", "Course"],
         "score": 0.85, "heat": 90, "published_at": "2026-12-10T00:00:00Z", "meta": {}},
        {"id": "a3", "title": "Agent 入门课", "url": "https://example.com/a3",
         "source": "courses", "platform": "OtherPlat", "item_type": "course",
         "difficulty": "入门", "skills": ["Agent"], "tags": ["Agent", "Course"],
         "score": 0.8, "heat": 80, "published_at": "2026-12-11T00:00:00Z", "meta": {}},
        {"id": "a4", "title": "AI-103 备考课", "url": "https://example.com/a4",
         "source": "courses", "platform": "TestPlat", "item_type": "course",
         "difficulty": "入门", "skills": ["AI"], "tags": ["AI", "Course"],
         "score": 0.7, "heat": 60, "published_at": "2026-12-09T00:00:00Z", "meta": {}},
        {"id": "a5", "title": "Mobile 入门", "url": "https://example.com/a5",
         "source": "rss", "platform": "RSS", "item_type": "news",
         "difficulty": "入门", "skills": ["Mobile"], "tags": ["Mobile"],
         "score": 0.6, "heat": 40, "published_at": "2026-12-11T00:00:00Z", "meta": {}},
        {"id": "j1", "title": "Agent Job", "url": "https://example.com/j1",
         "source": "jobs", "platform": "Jobs", "item_type": "job",
         "skills": ["Agent", "RAG"], "job_skills": ["Agent", "RAG"], "tags": [],
         "score": 0.5, "heat": 10, "published_at": "2026-12-11T00:00:00Z", "meta": {}},
    ]
    states = {"a1": {"completed": True, "read": True,
                     "completed_at": "2026-12-12T00:00:00Z"}}
    profile = {"role": "Agent 开发工程师", "my_skills": ["Python"],
               "target_certs": ["AI-103"], "onboarded": True}
    radar = [{"skill": "Agent", "mentions": 5, "share": 0.5},
             {"skill": "RAG", "mentions": 4, "share": 0.4}]
    path = [{"id": "a2"}, {"id": "a3"}]
    certs = [{"code": "AI-103", "title": "AI-103", "skills": ["AI"],
              "prep_courses": [{"title": "AI-103 备考课", "url": "https://example.com/a4"}]}]
    return {"items": items, "states": states, "profile": profile, "radar": radar,
            "path": path, "certs": certs, "now": now.isoformat()}


def test_js_python_parity():
    html = (Path(__file__).resolve().parents[1] /
            "learn_signal_hub/web/public.html").read_text(encoding="utf-8")
    # 权重常量静态守卫（node 不可用时也生效）
    assert "gap:0.30" in html and "next_step:0.24" in html and "skip_similar:0.22" in html
    fixture = _parity_fixture()
    py_items = []
    for row in fixture["items"]:
        item = LearningItem.from_dict({**row, "extra": row.get("meta") or {}})
        item.item_type = row["item_type"]
        item.extra["difficulty_label"] = row.get("difficulty", "")
        py_items.append(item)
    # Python 端用 dict 条目与 JS 同输入（difficulty 字段直达）
    py_recs = recommend_items(fixture["items"], fixture["states"],
                              fixture["profile"], radar=fixture["radar"],
                              path=fixture["path"], certs=fixture["certs"],
                              top_n=5, now=NOW)
    py_top = [r["id"] for r in py_recs]
    assert py_top and py_top[0] in ("a2", "a3")
    node = shutil.which("node")
    if not node:
        return  # 静态守卫已覆盖；node 可用时走真 parity
    start = html.index("/* RECOMMEND_CORE_START */")
    end = html.index("/* RECOMMEND_CORE_END */") + len("/* RECOMMEND_CORE_END */")
    core = html[start:end]
    script = core + """
const fixture = JSON.parse(process.argv[2]);
const recs = recRecommend(fixture.items, fixture.states, fixture.profile,
  fixture.radar, fixture.path, fixture.certs, 5, Date.parse(fixture.now));
console.log(JSON.stringify(recs.map(r => r.id)));
"""
    with tempfile.TemporaryDirectory() as tmp:
        js_file = Path(tmp) / "parity.js"
        js_file.write_text(script, encoding="utf-8")
        out = subprocess.run([node, str(js_file), json.dumps(fixture)],
                             capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    js_top = json.loads(out.stdout.strip().splitlines()[-1])
    assert js_top == py_top, f"JS {js_top} != Python {py_top}"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
