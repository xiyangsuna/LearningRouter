"""v1.6 测试：数据质量（摘要回填/打标黄金集/课程主技能/过期归档）、全文阅读、规则引擎、技能图谱。"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.cli import main as cli_main
from learn_signal_hub.collectors.courses import (
    assign_course_primary_skill, course_primary_skill, primary_skill_of)
from learn_signal_hub.collectors.rss_aggregator import tag_item
from learn_signal_hub.config import load_config
from learn_signal_hub.fulltext import (
    PoliteFetcher, backfill_summary, extract_full_text, fetch_full_text)
from learn_signal_hub.models import LearningItem
from learn_signal_hub.pipeline.daily_brief import render_brief
from learn_signal_hub.pipeline.learning import learning_path
from learn_signal_hub.pipeline.quality import (
    age_days, is_archived, quality_metrics, split_archived, stale_factor)
from learn_signal_hub.pipeline.recommend import recommend_bundle
from learn_signal_hub.pipeline.route import build_route
from learn_signal_hub.pipeline.scoring import score_item
from learn_signal_hub.pipeline.skill_graph import build_skill_graph, skill_layers
from learn_signal_hub.rules import (
    apply_rules, load_rules, normalize_rules, save_rules)
from learn_signal_hub.rules import test_rules as rules_test_report
from learn_signal_hub.site import build_site_data
from learn_signal_hub.storage import LearningStore

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def item(title, url="https://example.com/a", source="rss:Test", platform="Test",
         item_type="news", summary="", skills=None, days_old=0, extra=None):
    published = (NOW - timedelta(days=days_old)).isoformat() if days_old is not None else ""
    return LearningItem(
        title=title, url=url, source=source, platform=platform,
        item_type=item_type, summary=summary, skills=skills or [],
        published_at=published, extra=extra or {})


# ---------- 打标黄金集 ----------

GOLDEN = [
    # (title, summary, source, platform, item_type, expected ⊆, forbidden)
    ("Kubernetes 部署实战教程", "用 K8s 编排容器服务", "rss:Test", "Test", "news", ["DevOps"], []),
    ("RAG 检索增强生成实战", "向量检索与文档问答", "rss:Test", "Test", "news", ["RAG"], []),
    ("Prompt Engineering 指南", "提示词设计方法论", "rss:Test", "Test", "news", ["Prompt"], []),
    ("LangChain 构建智能体应用", "用 LangChain 做 agent 编排", "rss:Test", "Test", "news", ["Agent"], []),
    ("Claude 发布新模型", "Anthropic 更新模型能力", "rss:Anthropic", "Anthropic", "news", ["AI", "LLM"], []),
    ("大模型推理加速：KV Cache 优化", "降低推理延迟", "rss:Test", "Test", "news", ["LLM"], []),
    ("Python 数据分析入门", "pandas 处理表格数据", "rss:Test", "Test", "news", ["Python"], []),
    ("Java 虚拟线程深入", "JDK 21 并发模型", "rss:Test", "Test", "news", ["Java"], []),
    ("React 19 新特性", "前端框架更新", "rss:Test", "Test", "news", ["Frontend"], []),
    ("Spring Boot 微服务实践", "后端服务拆分", "rss:Test", "Test", "news", ["Backend", "Java"], []),
    ("SQL 查询优化实战", "索引与执行计划", "rss:Test", "Test", "news", ["Data"], []),
    ("Docker 容器编排指南", "镜像与容器管理", "rss:Test", "Test", "news", ["DevOps"], []),
    ("零信任安全架构", "网络安全防护体系", "rss:Test", "Test", "news", ["Security"], []),
    ("MCP 协议入门", "模型上下文协议工具接入", "rss:Test", "Test", "news", ["MCP"], []),
    ("LLM 评测流水线", "构建 eval 基准与回归", "rss:Test", "Test", "news", ["Eval", "LLM"], []),
    ("Flutter 跨平台开发", "一套代码跑 iOS 与 Android", "rss:Test", "Test", "news", ["Mobile"], []),
    ("线性代数基础", "矩阵与向量空间", "rss:Test", "Test", "news", ["Math"], []),
    ("转发部署工程师是做什么的", "FDE 在客户现场交付", "rss:Test", "Test", "news", ["FDE"], []),
    ("Whisper 语音识别更新", "语音转文字模型", "rss:Test", "Test", "news", ["AI"], []),
    ("机器人具身智能进展", "人形机器人控制", "rss:Test", "Test", "news", ["AI"], []),
    ("微调大模型实战", "LoRA 训练流程", "rss:Test", "Test", "news", ["LLM"], []),
    ("向量数据库选型", "embedding 存储对比", "rss:Test", "Test", "news", ["RAG"], []),
    ("GraphQL API 设计", "接口与模式设计", "rss:Test", "Test", "news", ["Backend"], []),
    ("TypeScript 类型体操", "高级类型技巧", "rss:Test", "Test", "news", ["Frontend"], []),
    ("Android 性能优化", "启动与渲染优化", "rss:Test", "Test", "news", ["Mobile"], []),
    ("概率论与统计推断", "贝叶斯方法", "rss:Test", "Test", "news", ["Math"], []),
    ("渗透测试入门", "漏洞扫描与利用", "rss:Test", "Test", "news", ["Security"], []),
    ("CI/CD 流水线最佳实践", "持续集成与交付", "rss:Test", "Test", "news", ["DevOps"], []),
    ("数据仓库建模", "数仓分层与 ETL", "rss:Test", "Test", "news", ["Data"], []),
    ("多智能体协作框架", "multi-agent 编排", "rss:Test", "Test", "news", ["Agent"], []),
    ("思维链提示技巧", "chain-of-thought 用法", "rss:Test", "Test", "news", ["Prompt"], []),
    ("模型评测基准发布", "benchmark 结果公布", "rss:Test", "Test", "news", ["Eval"], []),
    ("Gemini 新模型发布", "Google 更新大模型", "rss:Google AI Blog", "Google AI Blog", "news", ["LLM", "AI"], []),
    ("Ollama 本地部署大模型", "本地推理运行", "rss:Test", "Test", "news", ["LLM"], []),
    ("Spring AI 入门", "Java 生态的 AI 框架", "rss:Test", "Test", "news", ["Java"], []),
    ("今天天气不错", "出门晒太阳", "v2ex", "V2EX", "news", ["Discussion"], []),
    ("Notion 模板商店", "效率工具上新", "producthunt", "Product Hunt", "tool", ["Tool"], []),
    ("招聘 Java 开发工程师", "3 年经验，上海", "jobs", "V2EX 酷工作", "job", ["Career", "Java"], []),
    ("3D 动画制作教程", "短片制作流程", "youtube", "YouTube", "video", ["Video"], []),
    ("隐私保护新规解读", "数据合规要求", "rss:Test", "Test", "news", ["Security"], []),
    ("Rust 异步运行时", "tokio 原理", "rss:Test", "Test", "news", ["Backend"], []),
    ("iPhone 新款发布", "手机硬件升级", "rss:Test", "Test", "news", ["Mobile"], []),
    ("服务器成本优化", "云服务器降本", "rss:Test", "Test", "news", ["DevOps"], []),
    ("Hugging Face 发布新数据集", "开源模型与数据", "rss:Hugging Face", "Hugging Face", "news", ["AI"], []),
    ("Agent 工具调用可靠性", "function calling 失败重试", "rss:Test", "Test", "news", ["Agent"], []),
]


def test_tagging_golden_set_accuracy():
    misses = []
    for title, summary, source, platform, item_type, expected, forbidden in GOLDEN:
        tagged = tag_item(item(title, source=source, platform=platform,
                               item_type=item_type, summary=summary))
        skills = set(tagged.skills)
        ok = set(expected) <= skills and not (set(forbidden) & skills)
        if not ok:
            misses.append(f"{title}: 期望 {expected} 实得 {sorted(skills)}")
    accuracy = (len(GOLDEN) - len(misses)) / len(GOLDEN)
    assert accuracy >= 0.90, f"打标黄金集准确率 {accuracy:.2%} < 90%：\n" + "\n".join(misses)
    print(f"打标黄金集准确率 {accuracy:.1%}（{len(GOLDEN) - len(misses)}/{len(GOLDEN)}）")


def test_tagging_priors_recorded_and_honest():
    # 无任何技术信号的 V2EX 生活帖只得 Discussion，不硬塞技能
    life = tag_item(item("求推荐一家好吃的面馆", source="v2ex", platform="V2EX"))
    assert life.skills == ["Discussion"]
    assert any("Discussion" in p for p in life.extra.get("tag_priors") or [])
    # AI 实验室博客无关键词时靠来源先验得 AI
    lab = tag_item(item("Introducing our newest release", source="rss:Anthropic",
                        platform="Anthropic"))
    assert "AI" in lab.skills


# ---------- 课程主技能严格性 ----------

def test_course_primary_strictness():
    copilot = item("Get ready to work with Microsoft Copilot",
                   item_type="course", source="courses", platform="Microsoft Learn",
                   summary="Learn how Copilot helps with productivity and security basics.",
                   skills=["AI", "Security"])
    assign_course_primary_skill(copilot)
    assert primary_skill_of(copilot) != "Security", copilot.extra
    assert primary_skill_of(copilot) == "AI"

    bedrock = item("Amazon Bedrock Getting Started",
                   item_type="course", source="courses", platform="AWS Skill Builder",
                   summary="Build generative AI applications with foundation models.",
                   skills=["Backend", "LLM"])
    assign_course_primary_skill(bedrock)
    assert primary_skill_of(bedrock) == "LLM", bedrock.extra

    security = item("网络安全入门：威胁与防护",
                    item_type="course", source="courses", platform="Test",
                    summary="安全基础课程", skills=["Security", "AI"])
    assign_course_primary_skill(security)
    assert primary_skill_of(security) == "Security"

    # 摘要证据强但标题无证据时 Security/Backend/Data 不可为主技能
    primary, _evidence, _basis, _scores = course_primary_skill(
        "云平台运营实务",
        "security security security 网络安全 渗透测试 漏洞",
        "", ["Security", "Backend"])
    assert primary not in {"Security", "Backend", "Data"}, primary

    # 显式种子主技能可绕过标题证据（策展可信）
    fde = item("客户现场交付方法论", item_type="course", source="courses",
               platform="Test", summary="现场交付", skills=["FDE"],
               extra={"seed_primary": "FDE"})
    assign_course_primary_skill(fde)
    assert primary_skill_of(fde) == "FDE"


# ---------- 过期降权与归档 ----------

def test_stale_and_archive_boundaries():
    assert age_days(item("a", days_old=10), NOW) == 10
    assert stale_factor(item("a", days_old=89), NOW) == 1.0
    assert stale_factor(item("a", days_old=91), NOW) == 0.55
    assert stale_factor(item("a", days_old=179), NOW) == 0.55
    assert stale_factor(item("a", days_old=181), NOW) == 0.3
    assert not is_archived(item("a", days_old=179), NOW)
    assert is_archived(item("a", days_old=181), NOW)
    # 课程/证书豁免
    old_course = item("老课程", item_type="course", days_old=400)
    assert stale_factor(old_course, NOW) == 1.0 and not is_archived(old_course, NOW)
    assert not is_archived(item("老证书", item_type="cert", days_old=400), NOW)
    # 无日期不归档
    assert not is_archived(item("无日期", days_old=None), NOW)
    visible, archived = split_archived(
        [item("新", days_old=1), item("旧", days_old=300), old_course], NOW)
    assert [i.title for i in archived] == ["旧"]
    assert len(visible) == 2


def test_stale_demotes_score_and_path_excludes_archived():
    fresh = item("RAG 新文章", summary="RAG 检索增强", skills=["RAG"], days_old=2)
    stale = item("RAG 旧文章", summary="RAG 检索增强", skills=["RAG"], days_old=120)
    assert score_item(fresh, now=NOW) > score_item(stale, now=NOW)
    archived = item("RAG 归档文章", summary="RAG 检索增强", skills=["RAG"], days_old=300)
    path = learning_path([fresh, archived])
    titles = [step["title"] for step in path]
    assert "RAG 归档文章" not in titles


def test_quality_metrics_accounted():
    with_summary = item("有摘要", summary="摘要内容")
    failed = item("抓取失败", extra={"summary_fetch": {"status": "robots"}})
    missing = item("真缺失")
    untagged = item("无标签", summary="有摘要但无技能")
    metrics = quality_metrics([with_summary, failed, missing, untagged], NOW)
    assert metrics["summary_accounted"] == 3
    assert metrics["missing_summary"] == 1
    assert metrics["summary_accounted_coverage"] == 0.75
    assert metrics["untagged"] == 4


# ---------- 全文提取与摘要回填 ----------

FIXTURE_HTML = """
<html><head><title>测试文章</title>
<meta name="description" content="这是一篇关于 RAG 系统优化的测试文章，介绍检索质量提升方法。">
<script>var secret = "SCRIPT_NOISE";</script></head>
<body>
<header><nav><a href="/">NAV_HOME_LINK</a> <a href="/x">NAV_MENU_LINK</a></nav></header>
<aside><p>SIDEBAR_NOISE 这是侧边栏广告文字，不应出现在正文中。</p>
<a href="/ad">广告链接一二三四五六七八九十</a></aside>
<article>
<h2>检索质量为什么重要</h2>
<p>检索增强生成系统的质量上限由检索环节决定。如果召回的文档不相关，再强的生成模型也只能编造答案，因此第一步是把召回率做上去。</p>
<p>第二步是重排序：用交叉编码器对候选片段重新打分，把最相关的片段放到上下文前面，这一步通常能带来明显的准确率提升。</p>
<ul><li>召回阶段追求覆盖面</li><li>重排阶段追求精度</li></ul>
<pre>def rerank(query, docs):\n    return sorted(docs, key=lambda d: score(query, d))</pre>
<blockquote>先测召回，再谈生成。</blockquote>
</article>
<footer><p>FOOTER_NOISE 版权所有</p></footer>
</body></html>
"""


def fake_fetcher_factory(pages, robots="User-agent: *\nAllow: /\n"):
    calls = []

    def fetch(url):
        calls.append(url)
        if url.endswith("/robots.txt"):
            return 200, robots
        if url in pages:
            return 200, pages[url]
        return 404, ""

    fetch.calls = calls
    return fetch


def test_fulltext_extraction_fixture():
    result = extract_full_text(FIXTURE_HTML)
    assert result["status"] == "ok", result
    text = result["text"]
    assert "检索质量为什么重要" in text
    assert "召回率做上去" in text
    assert "def rerank" in text
    assert "先测召回" in text
    for noise in ("NAV_HOME_LINK", "SIDEBAR_NOISE", "FOOTER_NOISE", "SCRIPT_NOISE"):
        assert noise not in text, noise
    types = [b["type"] for b in result["blocks"]]
    assert "heading" in types and "code" in types and "list_item" in types
    assert result["chars"] > 100 and result["paragraphs"] >= 2


def test_fulltext_skip_balance_with_void_and_noise_elements():
    # 真实页面充满 <img>/<input> 空元素与 class 噪声容器：
    # 跳过计数必须按标签配对出栈，否则正文会被整段吞掉（实测回归）。
    html = """
    <html><body>
    <div class="site-header"><img src="logo.png"><p>页眉噪声文字不应出现</p></div>
    <article>
      <img src="hero.png">
      <p>第一段正文：这是足够长的真实段落内容，用来验证空元素之后正文仍能被提取出来。</p>
      <div class="share-buttons"><p>分享按钮噪声</p></div>
      <p>第二段正文：分享区之后的段落同样应该保留，说明噪声容器出栈后解析恢复正常。</p>
      <input type="text" placeholder="搜索">
      <p>第三段正文：输入框之后的内容也不能丢，空元素不参与跳过配对。</p>
    </article>
    <div class="footer-links"><p>页脚噪声</p></div>
    </body></html>
    """
    result = extract_full_text(html)
    assert result["status"] == "ok", result
    for keep in ("第一段正文", "第二段正文", "第三段正文"):
        assert keep in result["text"], keep
    for noise in ("页眉噪声", "分享按钮噪声", "页脚噪声"):
        assert noise not in result["text"], noise


def test_summary_backfill_meta_first_paragraph_and_failures():
    page_no_meta = ("<html><body><article><p>这是一段足够长的首段文字，用来验证没有 meta "
                    "描述时能从正文第一段提取摘要，长度超过四十个字符。</p>"
                    "<p>第二段继续展开细节内容，补充更多背景信息与例子说明。</p></article></body></html>")
    fetch = fake_fetcher_factory({
        "https://example.com/meta": FIXTURE_HTML,
        "https://example.com/first": page_no_meta,
    })
    fetcher = PoliteFetcher(fetcher=fetch, min_interval=0)

    meta_item = item("meta 文章", url="https://example.com/meta")
    assert backfill_summary(meta_item, fetcher)["status"] == "ok"
    assert "RAG 系统优化" in meta_item.summary
    assert meta_item.extra["summary_fetch"]["source"].startswith("meta")

    first_item = item("首段文章", url="https://example.com/first")
    assert backfill_summary(first_item, fetcher)["status"] == "ok"
    assert first_item.extra["summary_fetch"]["source"] == "first_paragraph"
    assert "首段文字" in first_item.summary

    gone = item("404 文章", url="https://example.com/gone")
    assert backfill_summary(gone, fetcher)["status"] == "http_error"
    assert gone.summary == "" and gone.extra["summary_fetch"]["reason"]

    unsafe = item("危险链接", url="javascript:alert(1)")
    record = backfill_summary(unsafe, fetcher)
    assert record["status"] == "failed" and record["reason"] == "unsafe_url"


def test_robots_disallow_and_rate_limit():
    robots = "User-agent: *\nDisallow: /private/\n"
    fetch = fake_fetcher_factory(
        {"https://example.com/private/x": FIXTURE_HTML,
         "https://example.com/public/y": FIXTURE_HTML},
        robots=robots)
    sleeps = []
    clock = {"t": 1000.0}

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock["t"] += seconds

    fetcher = PoliteFetcher(fetcher=fetch, min_interval=2.0,
                            clock=lambda: clock["t"], sleep=fake_sleep)
    blocked = item("私密文章", url="https://example.com/private/x")
    assert backfill_summary(blocked, fetcher)["status"] == "robots"
    assert blocked.extra["summary_fetch"]["reason"] == "robots_disallowed"

    first = item("公开一", url="https://example.com/public/y")
    second = item("公开二", url="https://example.com/public/y")
    assert backfill_summary(first, fetcher)["status"] == "ok"
    assert backfill_summary(second, fetcher)["status"] == "ok"
    # 同 URL 走缓存，不重复请求；不同 URL 同域应触发节流 sleep
    assert fetch.calls.count("https://example.com/public/y") == 1
    fetcher2 = PoliteFetcher(fetcher=fetch, min_interval=2.0,
                             clock=lambda: clock["t"], sleep=fake_sleep)
    fetch_full_text(item("公开", url="https://example.com/public/y"), fetcher2)
    fetch_full_text(item("公开二", url="https://example.com/public/z"), fetcher2)
    assert sleeps, "同域第二次请求应等待节流间隔"


def test_storage_full_text_and_search():
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            article = item("普通标题", summary="普通摘要")
            store.upsert_item(article)
            store.save_full_text(article.id, {
                "status": "ok", "text": "正文里有 独特关键词紫薯芋泥 的段落。",
                "blocks": [{"type": "paragraph", "text": "正文里有 独特关键词紫薯芋泥 的段落。"}],
                "title": "普通标题", "chars": 20})
            got = store.get_full_text(article.id)
            assert got and got["status"] == "ok" and "紫薯芋泥" in got["text"]
            hits = store.list_items(search="紫薯芋泥")
            assert [h["id"] for h in hits] == [article.id]
            assert store.items_missing_text() == []
            store.upsert_item(item("另一篇", url="https://example.com/b"))
            assert len(store.items_missing_text()) == 1
            assert len(store.items_missing_summary()) == 1
            missing = store.items_missing_summary()[0]
            store.update_summary(missing.id, "回填的摘要",
                                 {"status": "ok", "source": "meta", "at": "2026-12-13"})
            assert store.items_missing_summary() == []
            reloaded = store.get(missing.id)
            assert reloaded["summary"] == "回填的摘要"
            assert reloaded["extra"]["summary_fetch"]["status"] == "ok"


def test_storage_include_archived_filter():
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            store.upsert_item(item("新条目", url="https://example.com/new", days_old=3))
            store.upsert_item(item("旧条目", url="https://example.com/old", days_old=300))
            store.upsert_item(item("老课程", url="https://example.com/course",
                                   item_type="course", days_old=300))
            all_items = store.list_items(limit=10)
            assert len(all_items) == 3
            fresh_only = store.list_items(limit=10, include_archived=False)
            assert {i["title"] for i in fresh_only} == {"新条目", "老课程"}


# ---------- 规则引擎 ----------

def rule(id, action, match, tag="", enabled=True):
    return {"id": id, "name": "", "enabled": enabled, "match": match,
            "action": action, "tag": tag}


def test_rules_normalize_validation():
    for bad in ({"action": "bogus", "match": {"keyword": "x"}},
                {"action": "hide", "match": {}},
                {"action": "mute-source", "match": {}},
                {"action": "tag", "match": {"keyword": "x"}}):
        try:
            normalize_rules([bad])
            raise AssertionError(f"应拒绝非法规则 {bad}")
        except ValueError:
            pass
    dupes = normalize_rules([rule("a", "hide", {"keyword": "x"}),
                             rule("a", "pin", {"keyword": "y"})])
    assert [r["id"] for r in dupes] == ["a", "a-2"]


def test_rules_precedence_and_pin_order():
    items = [
        item("普通文章", url="https://example.com/1"),
        item("置顶我 Agent 精选", url="https://example.com/2", skills=["Agent"]),
        item("既置顶又隐藏 Agent", url="https://example.com/3", skills=["Agent"]),
        item("静音源文章", url="https://example.com/4", source="rss:Noisy"),
        item("打标对象", url="https://example.com/5", summary="讲检索的文章",
             skills=["Agent"]),
    ]
    rules = normalize_rules([
        rule("pin-agent", "pin", {"skill": "Agent"}),
        rule("hide-both", "hide", {"keyword": "既置顶又隐藏"}),
        rule("mute", "mute-source", {"source": "rss:Noisy"}),
        rule("tag-rag", "tag", {"keyword": "检索"}, tag="RAG"),
    ])
    result = apply_rules(items, rules)
    visible_titles = [i.title for i in result["visible"]]
    assert visible_titles[:2] == ["置顶我 Agent 精选", "打标对象"]  # 置顶组在前、组内保序
    assert visible_titles[2] == "普通文章"
    assert "既置顶又隐藏 Agent" not in visible_titles  # hide 胜过 pin
    assert "静音源文章" not in visible_titles  # mute 胜过一切
    assert result["hidden_count"] == 2
    assert result["muted_sources"] == ["rss:Noisy"]
    tagged_item = next(i for i in result["visible"] if i.title == "打标对象")
    assert "RAG" in tagged_item.tags
    assert "RAG" in tagged_item.skills  # 标签推导出技能
    assert "Agent" in tagged_item.skills  # 打标不抹掉已有技能
    # 中文关键词子串、英文词边界
    en = apply_rules([item("Agentless design", url="https://example.com/6")],
                     normalize_rules([rule("h", "hide", {"keyword": "agent"})]))
    assert en["hidden_count"] == 0
    report = rules_test_report(items, rules)
    assert report["hidden_count"] == 2 and len(report["rules"]) == 4
    assert report["pinned_count"] == 2 and report["tagged_count"] == 1


def test_rules_save_load_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "rules.json"
        rules = normalize_rules([rule("h1", "hide", {"keyword": "广告"})])
        save_rules(rules, path)
        loaded = load_rules(config={"rules_file": str(path)})
        assert loaded == rules
        assert load_rules(config={"rules_file": str(Path(td) / "missing.json")}) == []


def test_rules_propagate_to_brief_recommend_route():
    keep = item("RAG 检索实战课程", url="https://example.com/keep",
                item_type="course", summary="RAG 课程", skills=["RAG"],
                extra={"liveness_status": "alive", "duration_minutes": 60})
    hidden = item("广告软文 RAG 课程", url="https://example.com/ad",
                  item_type="course", summary="广告", skills=["RAG"],
                  extra={"liveness_status": "alive", "duration_minutes": 60})
    items = [keep, hidden]
    rules = normalize_rules([rule("hide-ad", "hide", {"keyword": "广告"})])
    brief = render_brief(items, rules=rules)
    assert "广告软文" not in brief
    assert "已按规则隐藏 1 条" in brief

    bundle = recommend_bundle(items, state_map={}, profile={"role": "Agent 开发工程师"},
                              rules=rules, now=NOW)
    assert bundle["hidden_count"] == 1
    assert all(r["id"] != hidden.id for r in bundle["recommendations"])

    route = build_route(items, state_map={}, profile={"role": "Agent 开发工程师"},
                        rules=rules, now=NOW)
    assert route["hidden_count"] == 1
    assert all(s["id"] != hidden.id for s in route["steps"])

    # 已学完的隐藏条目仍计入进度（用户自己的学习记录不被规则抹掉）
    states = {hidden.id: {"completed": True, "completed_at": NOW.isoformat(),
                          "favorite": False, "read": True, "skipped": False,
                          "feedback": 0, "review": {}}}
    route_done = build_route(items, state_map=states,
                             profile={"role": "Agent 开发工程师"},
                             rules=rules, now=NOW)
    assert route_done["progress"]["completed_steps"] >= 1


# ---------- 技能图谱 ----------

def test_skill_graph_layers_and_nodes():
    layers = skill_layers()
    assert layers["RAG"] > layers["Prompt"]
    assert layers["MCP"] > layers["Agent"]
    items = [
        item("RAG 课", url="https://example.com/r", item_type="course",
             skills=["RAG"], extra={"liveness_status": "alive"}),
        item("Agent 文章", url="https://example.com/a", skills=["Agent"]),
    ]
    radar = [{"skill": "RAG", "share": 0.4, "mentions": 40, "delta7": 3,
              "domestic_share": 0.2},
             {"skill": "Agent", "share": 0.1, "mentions": 10, "delta7": -1,
              "domestic_share": 0.0}]
    graph = build_skill_graph(items, radar=radar)
    nodes = {n["skill"]: n for n in graph["nodes"]}
    assert len(nodes) == 17
    assert nodes["RAG"]["radius"] > nodes["Agent"]["radius"]  # 大小随市场占比
    assert nodes["RAG"]["x"] > nodes["Prompt"]["x"]
    assert "Prompt" in nodes["RAG"]["prerequisites"]
    assert "RAG" in nodes["Prompt"]["dependents"]
    assert nodes["RAG"]["top_items"]
    from learn_signal_hub.pipeline.route import SKILL_DEPS
    assert len(graph["edges"]) == sum(len(v) for v in SKILL_DEPS.values())
    assert graph["width"] > 0 and graph["height"] > 0


# ---------- 站点数据 / API / CLI ----------

def test_site_data_v16_fields():
    old = item("归档旧闻", url="https://example.com/old", days_old=300,
               summary="旧闻摘要")
    fresh = item("新鲜资讯", url="https://example.com/new", days_old=1,
                 summary="新鲜摘要")
    data = build_site_data([old, fresh])
    cards = {c["title"]: c for c in data["items"]}
    assert cards["归档旧闻"]["archived"] is True
    assert cards["新鲜资讯"]["archived"] is False
    assert cards["新鲜资讯"]["summary_status"] == "ok"
    assert cards["新鲜资讯"]["excerpt"]
    assert data["quality"]["archived_over_180d"] == 1
    assert data["stats"]["archived"] == 1
    assert data["skill_graph"]["nodes"]
    assert data["rules_defaults"]["defaults"] == []
    brief_titles = [b["title"] for b in data["brief_top"]]
    assert "归档旧闻" not in brief_titles


def test_api_v16_endpoints():
    from learn_signal_hub.web.server import create_server

    with tempfile.TemporaryDirectory() as td:
        config = load_config()
        config["rules_file"] = str(Path(td) / "rules.json")
        server = create_server(port=0, db_path=Path(td) / "t.db", config=config)
        store = server.store
        article = item("RAG 文章", url="https://example.com/rag", summary="RAG 摘要",
                       skills=["RAG"])
        old = item("归档旧闻", url="https://example.com/old", days_old=300,
                   summary="旧闻")
        store.upsert_item(article)
        store.upsert_item(old)
        store.save_full_text(article.id, {
            "status": "ok", "text": "全文正文内容，包含检索细节。",
            "blocks": [{"type": "paragraph", "text": "全文正文内容，包含检索细节。"}],
            "title": "RAG 文章", "chars": 13})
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
            text = get(f"/api/items/{article.id}/text")
            assert text["status"] == "ok" and "检索细节" in text["text"]
            missing = get(f"/api/items/{old.id}/text")
            assert missing["status"] == "not_fetched" and missing["excerpt"] == "旧闻"

            listing = get("/api/items")
            titles = [i["title"] for i in listing["items"]]
            assert "归档旧闻" not in titles  # 默认不含归档
            assert listing["meta"]["archived_count"] == 1
            with_archived = get("/api/items?archived=1")
            assert "归档旧闻" in [i["title"] for i in with_archived["items"]]

            posted = post("/api/rules", {"rules": [
                rule("hide-old", "hide", {"keyword": "归档"})]})
            assert posted["test"]["hidden_count"] == 1
            hidden_listing = get("/api/items?archived=1")
            assert "归档旧闻" not in [i["title"] for i in hidden_listing["items"]]
            assert hidden_listing["meta"]["hidden_count"] == 1
            shown = get("/api/items?archived=1&show_hidden=1")
            assert "归档旧闻" in [i["title"] for i in shown["items"]]

            quality = get("/api/quality")["quality"]
            assert quality["total"] == 2 and quality["archived_over_180d"] == 1
            graph = get("/api/graph")["skill_graph"]
            assert len(graph["nodes"]) == 17 and graph["edges"]
            rules_get = get("/api/rules")
            assert rules_get["rules"][0]["description"].startswith("关键词")
        finally:
            server.shutdown()


def test_cli_rules_quality_fetch_text():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "config.json"
        cfg.write_text(json.dumps({"rules_file": str(Path(td) / "rules.json")}),
                       encoding="utf-8")
        db = str(Path(td) / "t.db")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli_main(["--config", str(cfg), "--db", db, "rules", "add",
                             "--action", "hide", "--keyword", "广告"]) == 0
            assert cli_main(["--config", str(cfg), "--db", db, "rules", "list"]) == 0
            assert cli_main(["--config", str(cfg), "--db", db, "rules", "test",
                             "--sample"]) == 0
            exported = Path(td) / "export.json"
            assert cli_main(["--config", str(cfg), "--db", db, "rules", "export",
                             "--output", str(exported)]) == 0
        text = out.getvalue()
        assert "已添加规则" in text and "hide" in text
        payload = json.loads(exported.read_text(encoding="utf-8"))
        assert payload["rules"][0]["match"]["keyword"] == "广告"

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli_main(["--config", str(cfg), "--db", db, "quality",
                             "--sample", "--json"]) == 0
        metrics = json.loads(out.getvalue())["after"]
        assert metrics["total"] > 0 and "tagging_coverage" in metrics

        with LearningStore(db) as store:
            article = item("本地全文文章", url="https://example.com/local")
            store.upsert_item(article)
            store.save_full_text(article.id, {
                "status": "ok", "text": "本地保存的全文。", "blocks": [],
                "title": "本地全文文章", "chars": 8})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            # 全部文章型条目已有成功全文时不联网、直接报无待抓
            assert cli_main(["--config", str(cfg), "--db", db, "fetch-text",
                             "--all-missing"]) == 0
            assert cli_main(["--config", str(cfg), "--db", db, "fetch-text",
                             "--item", "不存在的-id"]) == 2
        assert "没有待抓全文" in out.getvalue()


# ---------- JS 规则 parity 与语法 ----------

def _extract(html: str, start: str, end: str) -> str:
    return html.split(start, 1)[1].split(end, 1)[0]


def test_js_rules_parity_and_syntax():
    node = shutil.which("node")
    public = (Path(__file__).resolve().parents[1] /
              "learn_signal_hub/web/public.html").read_text(encoding="utf-8")
    dashboard = (Path(__file__).resolve().parents[1] /
                 "learn_signal_hub/web/static/index.html").read_text(encoding="utf-8")
    if not node:
        print("跳过 JS parity：未找到 node")
        return
    # 两份前端脚本语法检查
    for name, html in (("public", public), ("dashboard", dashboard)):
        scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
        assert scripts, name
        for idx, script in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js",
                                             delete=False) as fh:
                fh.write(script)
                path = fh.name
            proc = subprocess.run([node, "--check", path],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, f"{name} 脚本 {idx} 语法错误：{proc.stderr[:500]}"

    core = _extract(public, "/* RULES_CORE_START */", "/* RULES_CORE_END */")
    fixture_items = [
        {"id": "i1", "title": "普通文章", "summary": "", "source": "rss:A",
         "item_type": "news", "platform": "A", "skills": [], "tags": [], "job_skills": []},
        {"id": "i2", "title": "Agent 精选", "summary": "", "source": "rss:A",
         "item_type": "news", "platform": "A", "skills": ["Agent"], "tags": [], "job_skills": []},
        {"id": "i3", "title": "广告软文", "summary": "推广", "source": "rss:B",
         "item_type": "news", "platform": "B", "skills": [], "tags": [], "job_skills": []},
        {"id": "i4", "title": "RAG 深度文", "summary": "讲 RAG", "source": "rss:A",
         "item_type": "news", "platform": "A", "skills": [], "tags": [], "job_skills": []},
    ]
    fixture_rules = [
        rule("pin-agent", "pin", {"skill": "Agent"}),
        rule("hide-ad", "hide", {"keyword": "广告"}),
        rule("tag-rag", "tag", {"keyword": "RAG"}, tag="重点"),
        rule("mute-b", "mute-source", {"source": "rss:B"}),
    ]
    py_result = apply_rules(fixture_items, fixture_rules)
    js_code = core + f"""
const items={json.dumps(fixture_items, ensure_ascii=False)};
const rules={json.dumps(fixture_rules, ensure_ascii=False)};
const r=rulesApply(items,rules);
console.log(JSON.stringify({{hidden_ids:r.hidden_ids,pinned_ids:r.pinned_ids,tagged:r.tagged,visible_ids:r.visible.map(i=>i.id)}}));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(js_code)
        path = fh.name
    proc = subprocess.run([node, path], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr[:500]
    js_result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert sorted(js_result["hidden_ids"]) == sorted(py_result["hidden_ids"])
    assert js_result["pinned_ids"] == py_result["pinned_ids"]
    assert js_result["tagged"] == py_result["tagged"]
    assert js_result["visible_ids"] == [i["id"] for i in py_result["visible"]]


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
