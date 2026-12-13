"""去重、打标、评分测试。

既可以 pytest 运行，也可以直接 `python tests/test_dedup_tagging_scoring.py` 运行。
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.collectors.rss_aggregator import dedup_items, parse_feed, tag_item
from learn_signal_hub.models import LearningItem, normalize_url
from learn_signal_hub.pipeline.daily_brief import load_sample_items, render_brief
from learn_signal_hub.pipeline.scoring import diverse_top, rank_items, score_item


def test_normalize_url_strips_tracking():
    assert normalize_url("https://Example.com/a/?utm_source=rss#top") == "https://example.com/a"


def test_dedup_by_url_and_title():
    items = [
        LearningItem(title="RAG 知识库入门", url="https://example.com/rag?utm_source=x", heat=10),
        LearningItem(title="RAG 知识库入门", url="https://example.com/rag", heat=5),
        LearningItem(title="完全不同的标题", url="https://example.com/other", heat=1),
    ]
    kept = dedup_items(items)
    assert len(kept) == 2
    assert kept[0].heat == 10  # 保留热度更高的一条


def test_tagging_keywords():
    item = tag_item(LearningItem(title="Python Agent 与 RAG 实战", url="https://example.com/x",
                                 summary="大模型智能体、向量知识库"))
    assert {"Python", "Agent", "RAG", "AI"} <= set(item.tags)


def test_parse_sample_rss_and_dedup():
    xml = (Path(__file__).resolve().parents[1] / "sample_data" / "sample_rss.xml").read_text(encoding="utf-8")
    items = dedup_items(parse_feed(xml))
    assert len(items) == 2  # 3 条里有 1 条重复


def test_scoring_prefers_relevant_fresh_hot():
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    good = LearningItem(title="AI Agent 项目", url="https://example.com/good", source="github",
                        source_type="project", tags=["AI", "Agent"], heat=2000,
                        published_at="2026-12-11T00:00:00Z", extra={"language": "Python"})
    weak = LearningItem(title="旧闻", url="https://example.com/weak", tags=[], heat=1,
                        published_at="2025-01-01T00:00:00Z")
    assert score_item(good, now=now) > score_item(weak, now=now)
    assert rank_items([weak, good], now=now)[0][0] is good


def test_sample_brief_renders():
    brief = render_brief(load_sample_items(), today="2026-12-12")
    assert "每日学习简报" in brief
    assert "今日 3 个小项目建议" in brief


def test_tag_item_orders_skills_by_evidence_not_alphabet():
    # 摘要顺带提到 AI，不该让 Java 面试指南的主技能变成 AI
    item = tag_item(LearningItem(
        title="JavaGuide 面试指南", url="https://example.com/javaguide",
        summary="Java 面试 & 后端通用面试指南，覆盖数据库、分布式与 AI 应用开发"))
    assert item.skills[0] == "Java", item.skills
    assert item.skills.index("AI") > item.skills.index("Backend"), item.skills
    ai_item = tag_item(LearningItem(
        title="AI Agent 入门", url="https://example.com/ai-agent",
        summary="用 Python 写一个智能体"))
    assert ai_item.skills[0] in ("AI", "Agent"), ai_item.skills


def test_diverse_top_caps_same_source_and_backfills():
    ranked = []
    for i in range(10):
        ranked.append((LearningItem(title=f"gh{i}", url=f"https://example.com/gh{i}",
                                    source="github", item_type="project"), 1.0 - i * 0.001))
    for i in range(10):
        ranked.append((LearningItem(title=f"rss{i}", url=f"https://example.com/rss{i}",
                                    source="rss", item_type="news"), 0.9 - i * 0.001))
    for i in range(10):
        ranked.append((LearningItem(title=f"paper{i}", url=f"https://example.com/paper{i}",
                                    source="arxiv", item_type="paper"), 0.8 - i * 0.001))
    top = diverse_top(ranked, 10)
    assert len(top) == 10
    assert sum(1 for item, _ in top if item.source == "github") == 4
    assert sum(1 for item, _ in top if item.source == "rss") == 4
    assert sum(1 for item, _ in top if item.source == "arxiv") == 2
    # 只有单一来源时限额不凑不满：按原序补回
    assert len(diverse_top(ranked[:10], 10)) == 10
    assert diverse_top(ranked, 0) == []


def test_rank_items_tie_breaks_by_heat_then_freshness():
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    base = dict(source="github", source_type="project", tags=["AI", "Agent"],
                published_at="2026-12-12T00:00:00Z", extra={"language": "Python"})
    low = LearningItem(title="低热度", url="https://example.com/low", heat=100000, **base)
    high = LearningItem(title="高热度", url="https://example.com/high", heat=200000, **base)
    ranked = rank_items([low, high], now=now)
    assert ranked[0][1] == ranked[1][1]  # 分数饱和同分
    assert ranked[0][0] is high         # 同分按热度决胜，顺序确定


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
