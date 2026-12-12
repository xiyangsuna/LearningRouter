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
from learn_signal_hub.pipeline.scoring import rank_items, score_item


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


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
