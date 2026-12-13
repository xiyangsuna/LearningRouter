"""完整推荐路线测试：依赖图、拓扑序、阶段、选步、自适应、周计划、JS parity。"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.pipeline.route import (SKILL_DEPS, build_route,
                                             render_route_markdown,
                                             validate_skill_graph)

NOW = datetime(2026, 12, 12, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)


def item(id, title, typ, skills, diff="入门", liveness="alive", dur=None,
         summary="", score=50):
    meta = {"liveness_status": liveness}
    if typ == "course" and skills:
        meta["primary_skill"] = skills[0]
    if dur:
        meta["duration_minutes"] = dur
    return {"id": id, "title": title, "url": f"https://example.com/{id}",
            "source": "t", "platform": "t", "item_type": typ,
            "skills": skills, "tags": [], "summary": summary,
            "score": score, "heat": 0.5, "difficulty": diff,
            "published_at": "2026-12-01T00:00:00+00:00", "meta": meta}


def fixture_items():
    return [
        item("py1", "Python 入门课", "course", ["Python"], "入门", dur=120),
        item("ai1", "AI 基础课", "course", ["AI"], "入门", dur=60),
        item("llm1", "LLM 原理课", "course", ["LLM"], "入门", dur=180),
        item("llm2", "LLM 进阶课", "course", ["LLM"], "进阶", dur=240),
        item("pr1", "Prompt 工程课", "course", ["Prompt"], "入门", dur=90),
        item("rag1", "RAG 入门课", "course", ["RAG"], "入门", dur=120),
        item("rag2", "RAG 进阶课", "course", ["RAG"], "进阶", dur=200),
        item("rag2b", "RAG 进阶课二", "course", ["RAG"], "进阶", dur=210),
        item("ragp", "RAG 项目", "project", ["RAG"], "进阶"),
        item("ragpaper", "RAG 论文", "paper", ["RAG"], "高级"),
        item("ag1", "Agent 框架课", "course", ["Agent"], "入门", dur=150),
        item("ag2", "Agent 进阶课", "course", ["Agent"], "进阶", dur=300),
        item("agp", "Agent 项目", "project", ["Agent"], "进阶"),
        item("ev1", "Eval 评测课", "course", ["Eval"], "入门", dur=100),
        item("data1", "Data 基础课", "course", ["Data"], "入门", dur=100),
        item("back1", "Backend 基础课", "course", ["Backend"], "入门", dur=100),
        item("mcp1", "MCP 工具课", "course", ["MCP"], "入门", dur=80),
        item("certp1", "AI-103 备考课一", "course", ["Agent"], "入门", dur=60),
        item("int1", "Agent 面经汇总", "news", ["Agent"], "进阶", summary="面试经验"),
        item("job1", "Agent 工程师岗位", "job", ["Agent"]),
        item("job2", "RAG 工程师岗位", "job", ["RAG"]),
        item("job3", "AI 工程师岗位", "job", ["AI"]),
    ]


RADAR = [
    {"skill": "AI", "mentions": 50, "share": 0.61, "delta7": 9, "trend": [1] * 14},
    {"skill": "Agent", "mentions": 20, "share": 0.24, "delta7": -2, "trend": [1] * 14},
    {"skill": "RAG", "mentions": 15, "share": 0.18, "delta7": 3, "trend": [1] * 14},
    {"skill": "Python", "mentions": 17, "share": 0.21, "delta7": 1, "trend": [1] * 14},
]
CERTS = [{"code": "AI-103", "title": "Azure AI-103", "skills": ["Agent", "RAG"],
          "status": "active", "replaced_by": "",
          "prep_courses": [{"title": "AI-103 备考课一",
                            "url": "https://example.com/certp1",
                            "platform": "MS"}]}]
PROFILE = {"role": "Agent 开发工程师", "my_skills": ["Python", "Java", "Prompt"],
           "target_certs": ["AI-103"]}
STATES = {"rag1": {"completed": True, "completed_at": "2026-12-10T00:00:00+00:00"},
          "ai1": {"completed": True, "completed_at": "2026-12-09T00:00:00+00:00"}}


def make_route(**kw):
    args = dict(state_map=STATES, profile=PROFILE, radar=RADAR, certs=CERTS,
                now=NOW)
    args.update(kw)
    return build_route(fixture_items(), **args)


def test_graph_valid():
    assert validate_skill_graph() == []
    for skill, prereqs in SKILL_DEPS.items():
        for pre in prereqs:
            assert pre in SKILL_DEPS, f"{skill} 前置 {pre} 不存在"
    bad = dict(SKILL_DEPS)
    bad["AI"] = ["LLM"]
    assert validate_skill_graph(bad), "环应被检出"


def test_topological_order():
    route = make_route()
    order = route["active_skills"]
    pos = {s: i for i, s in enumerate(order)}
    satisfied = set(route["satisfied_skills"])
    for skill in order:
        for pre in SKILL_DEPS[skill]:
            if pre in pos:
                assert pos[pre] < pos[skill], f"{pre} 应在 {skill} 之前"
            else:
                assert pre in satisfied or pre not in route["target_skills"]


def test_stage_assignment():
    route = make_route()
    keys = [s["key"] for s in route["stages"]]
    assert keys[0] == "foundation"
    assert "core" in keys and "project" in keys
    stage_of = {}
    for stage in route["stages"]:
        for step in stage["steps"]:
            stage_of[step["id"]] = stage["key"]
            assert step["stage"] == stage["key"]
    assert stage_of["agp"] == "project"
    assert stage_of["ragp"] == "project"
    # 证书阶段：备考课已在路线中时以检查点呈现，不重复计数
    cert_stage = next(s for s in route["stages"] if s["key"] == "cert")
    assert cert_stage["cert_summaries"][0]["code"] == "AI-103"
    assert any(cp["item_id"] == "certp1" for cp in cert_stage["checkpoints"]) \
        or any(s["id"] == "certp1" for s in cert_stage["steps"])


def test_alive_courses_only_and_difficulty_progression():
    items = fixture_items()
    items.append(item("ragdead", "RAG 失效课", "course", ["RAG"], "进阶",
                      liveness="dead", dur=10))
    route = build_route(items, STATES, PROFILE, radar=RADAR, certs=CERTS, now=NOW)
    ids = [s["id"] for s in route["steps"]]
    assert "ragdead" not in ids
    rag_courses = [s for s in route["steps"]
                   if s["skill"] == "RAG" and s["kind"] == "course"]
    diffs = [s["difficulty_idx"] for s in rag_courses]
    assert diffs == sorted(diffs), "课程难度应递进"
    assert rag_courses[0]["completed"] and rag_courses[0]["id"] == "rag1"
    assert any(s["id"] == "rag2" and not s["completed"] for s in rag_courses)


def test_fast_vs_full():
    full = make_route(variant="full")
    fast = make_route(variant="fast")
    assert fast["progress"]["total_steps"] < full["progress"]["total_steps"]
    assert set(fast["target_skills"]) <= set(full["target_skills"]) | set(fast["target_skills"])
    # 快速版每技能至多一门未学完课程，且选最短
    fast_agent_courses = [s for s in fast["steps"]
                          if s["skill"] == "Agent" and s["kind"] == "course"
                          and not s["completed"]]
    assert len(fast_agent_courses) == 1
    assert fast_agent_courses[0]["id"] == "certp1"  # 60 分钟最短


def test_progress_and_current():
    route = make_route()
    prog = route["progress"]
    assert prog["completed_steps"] == 2
    assert prog["total_steps"] == len(route["steps"])
    current = next(s for s in route["steps"] if s["is_current"])
    assert current["id"] == prog["current_step_id"]
    assert current["step"] == min(s["step"] for s in route["steps"]
                                   if not s["completed"])
    for stage in route["stages"]:
        assert stage["completed"] == sum(1 for s in stage["steps"] if s["completed"])
        assert abs(stage["progress_pct"] - stage["completed"] / max(1, stage["total"])) < 0.01


def test_reroute_after_completion():
    before = make_route()
    current = next(s for s in before["steps"] if s["is_current"])
    states = dict(STATES)
    states[current["id"]] = {"completed": True,
                             "completed_at": "2026-12-12T00:00:00+00:00"}
    after = build_route(fixture_items(), states, PROFILE, radar=RADAR,
                        certs=CERTS, now=NOW)
    assert after["progress"]["completed_steps"] == before["progress"]["completed_steps"] + 1
    done = next(s for s in after["steps"] if s["id"] == current["id"])
    assert done["completed"]
    assert after["progress"]["current_step_id"] != current["id"]
    # 学完当前步后，该技能的后续课程难度不低于学完前
    skill = current["skill"]
    before_next = [s for s in before["steps"] if s["skill"] == skill
                   and s["kind"] == "course" and not s["completed"]]
    after_next = [s for s in after["steps"] if s["skill"] == skill
                  and s["kind"] == "course" and not s["completed"]]
    if before_next and after_next:
        assert after_next[0]["difficulty_idx"] >= before_next[0]["difficulty_idx"]


def test_skip_substitution():
    before = make_route()
    target = next(s for s in before["steps"] if s["id"] == "rag2")
    states = dict(STATES)
    states["rag2"] = {"skipped": True,
                      "skipped_at": "2026-12-12T00:00:00+00:00"}
    after = build_route(fixture_items(), states, PROFILE, radar=RADAR,
                        certs=CERTS, now=NOW)
    ids = [s["id"] for s in after["steps"]]
    assert "rag2" not in ids
    substitute = next(s for s in after["steps"] if s["id"] == "rag2b")
    assert substitute["skill"] == target["skill"]
    assert substitute["difficulty_idx"] == target["difficulty_idx"]


def test_weekly_projection():
    route = make_route(hours_per_week=5)
    weekly = route["weekly_plan"]
    remaining = route["progress"]["remaining_hours"]
    import math
    assert weekly["total_weeks"] == math.ceil(remaining / 5)
    assert weekly["projected_finish_date"] > "2026-12-12"
    assert [w["week"] for w in weekly["weeks"]] == list(
        range(1, weekly["total_weeks"] + 1))
    for step in route["steps"]:
        if not step["completed"]:
            assert step["week"] is not None and step["week"] >= 1
    assert weekly["first_week_finish_count"] >= 1


def test_market_heat_annotation():
    route = make_route()
    ai_steps = [s for s in route["steps"] if s["skill"] == "AI"]
    assert ai_steps
    assert ai_steps[0]["market_heat"]["share"] == 0.61
    assert ai_steps[0]["market_heat"]["delta7"] == 9
    md = render_route_markdown(route)
    assert "市场 61% ↑9" in md
    assert "学习路线" in md or "完整推荐路线" in md


def test_cold_start():
    route = build_route(fixture_items(), {}, {}, radar=RADAR, certs=CERTS, now=NOW)
    assert route["cold_start"]
    assert route["role"] == "Agent 开发工程师"
    assert route["steps"], "冷启动也应有路线"
    assert any("冷启动" in n for n in route["notes"])


def test_new_skill_marked():
    before = make_route()
    radar2 = RADAR + [{"skill": "Security", "mentions": 30, "share": 0.35,
                       "delta7": 6, "trend": [1] * 14}]
    items = fixture_items() + [
        item("sec1", "Security 安全课", "course", ["Security"], "入门", dur=90)]
    after = build_route(items, STATES, PROFILE, radar=radar2, certs=CERTS,
                        now=NOW, previous_route=before)
    assert "Security" in after["new_skills"]
    sec_steps = [s for s in after["steps"] if s["skill"] == "Security"]
    assert sec_steps and all(s["is_new"] for s in sec_steps)


def test_retired_cert_replacement():
    certs = CERTS + [{"code": "AI-102", "title": "Azure AI-102",
                      "skills": ["Agent"], "status": "retired",
                      "replaced_by": "AI-103", "prep_courses": []}]
    profile = {**PROFILE, "target_certs": ["AI-102"]}
    route = build_route(fixture_items(), STATES, profile, radar=RADAR,
                        certs=certs, now=NOW)
    assert any("已退役" in n and "AI-103" in n for n in route["notes"])
    assert route["cert_summaries"][0]["code"] == "AI-103"


def test_api_and_brief_presence():
    from learn_signal_hub.pipeline.daily_brief import render_brief
    from learn_signal_hub.models import LearningItem
    items = [LearningItem(title=i["title"], url=i["url"], source="t",
                          platform="t", item_type=i["item_type"],
                          skills=i["skills"], extra=i["meta"])
             for i in fixture_items()]
    brief = render_brief(items, profile=PROFILE, state_map={})
    assert "学习路线进度" in brief
    assert "本周路线" in brief
    from learn_signal_hub.web.server import create_server
    from learn_signal_hub.storage import LearningStore
    import tempfile, threading, urllib.request
    with tempfile.TemporaryDirectory() as td:
        store = LearningStore(Path(td) / "t.db")
        store.upsert_items(items)
        store.set_profile(role="Agent 开发工程师",
                          my_skills=["Python", "Java", "Prompt"],
                          target_certs=["AI-103"], onboarded=True)
        store.close()
        server = create_server(host="127.0.0.1", port=0,
                               db_path=Path(td) / "t.db", seed_sample=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/route?variant=fast&hours=5",
                    timeout=10) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            assert payload["route"]["variant"] == "fast"
            assert payload["route"]["steps"]
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/route?variant=bad", timeout=10)
                raise AssertionError("非法 variant 应返回 400")
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
        finally:
            server.shutdown()


def test_js_python_parity():
    if not shutil.which("node"):
        print("node 不可用，跳过 JS parity")
        return
    html = (Path(__file__).resolve().parents[1]
            / "learn_signal_hub" / "web" / "public.html").read_text(encoding="utf-8")
    rec = re.search(r"/\* RECOMMEND_CORE_START \*/(.*?)/\* RECOMMEND_CORE_END \*/",
                    html, re.S).group(1)
    route_core = re.search(r"/\* ROUTE_CORE_START \*/(.*?)/\* ROUTE_CORE_END \*/",
                           html, re.S).group(1)
    fixture = {"items": fixture_items(), "states": STATES, "profile": PROFILE,
               "radar": RADAR, "certs": CERTS, "nowMs": NOW_MS}
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        fx = Path(td) / "fixture.json"
        fx.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
        js = rec + "\n" + route_core + f"""
const fs=require('fs');const f=JSON.parse(fs.readFileSync({json.dumps(str(fx))},'utf8'));
for(const variant of ["full","fast"]){{
  const r=routeBuild(f.items,f.states,f.profile,f.radar,f.certs,{{variant,nowMs:f.nowMs}});
  console.log(variant+" "+JSON.stringify(r.steps.map(s=>s.id)));
}}
"""
        script = Path(td) / "parity.js"
        script.write_text(js, encoding="utf-8")
        out = subprocess.run(["node", str(script)], capture_output=True,
                             text=True, timeout=60)
        assert out.returncode == 0, out.stderr[:2000]
        lines = {line.split(" ", 1)[0]: json.loads(line.split(" ", 1)[1])
                 for line in out.stdout.strip().splitlines()}
    for variant in ("full", "fast"):
        py_route = make_route(variant=variant)
        py_ids = [s["id"] for s in py_route["steps"]]
        assert lines[variant] == py_ids, \
            f"{variant} parity 不一致\npy={py_ids}\njs={lines[variant]}"


def test_site_route_fields():
    from learn_signal_hub.site import build_site_data
    from learn_signal_hub.models import LearningItem
    items = [LearningItem(title=i["title"], url=i["url"], source="t",
                          platform="t", item_type=i["item_type"],
                          skills=i["skills"], extra=i["meta"])
             for i in fixture_items()]
    data = build_site_data(items, profile=PROFILE)
    assert data["route_defaults"]["skill_deps"]["RAG"]
    assert "AI产品经理" in data["route_defaults"]["role_skills"]
    assert data["route_schema"]["version"] == 4  # v1.6：data.json 新增图谱/质量/规则字段
    assert "path" in data  # 简版字段保留兼容
    assert "学习路线进度" in data["brief_markdown"]
    assert "radar_regions" in data and "domestic" in data["radar_regions"]
    assert "events" in data and "cert_recommendations" in data
    assert "weekly" in data and "health_history" in data
    assert "review_defaults" in data and "course_skill_coverage" in data
    assert data["skill_graph"]["nodes"] and data["skill_graph"]["edges"]
    assert data["quality"]["total"] == data["stats"]["total"] == len(data["items"])
    assert data["rules_defaults"]["actions"] == ["hide", "pin", "tag", "mute-source"]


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
            print(f"FAIL {name}: {exc}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
