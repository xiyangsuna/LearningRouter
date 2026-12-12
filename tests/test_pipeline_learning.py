"""聚合处理与学习转化测试：摘要、个人化评分、卡片、练习、项目想法、学习路径、配置。"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.config import interest_weights, load_config
from learn_signal_hub.models import LearningItem
from learn_signal_hub.pipeline.daily_brief import load_sample_items, render_brief
from learn_signal_hub.pipeline.learning import (generate_exercises, learning_path,
                                               make_card, project_ideas)
from learn_signal_hub.pipeline.scoring import rank_items, score_item
from learn_signal_hub.pipeline.summarize import rule_summary, summarize_item


def _item(**kw):
    base = dict(title="Python Agent 入门教程", url="https://example.com/agent",
                source="rss", summary="用 Python 做一个 AI Agent。支持工具调用和长期记忆。",
                tags=["AI", "Agent", "Python"], heat=100,
                published_at="2026-12-11T00:00:00Z")
    base.update(kw)
    return LearningItem(**base)


def test_rule_summary_fields():
    result = rule_summary(_item())
    assert result["one_liner"] and len(result["key_points"]) >= 1
    assert result["difficulty"] == "入门" and result["prerequisites"]
    assert result["engine"] == "rule"


def test_summary_falls_back_without_llm_key():
    for key in ("LEARNING_ROUTER_LLM_API_KEY", "OPENAI_API_KEY"):
        os.environ.pop(key, None)
    assert summarize_item(_item())["engine"] == "rule"


def test_personalized_scoring():
    liked = _item(url="https://example.com/liked", extra={"favorite": True, "feedback": 1})
    disliked = _item(url="https://example.com/disliked", extra={"feedback": -1, "read": True})
    assert score_item(liked) > score_item(_item()) > score_item(disliked)
    weighted = _item(tags=["Frontend"])
    assert score_item(_item(), interests={"AI": 1.0, "Agent": 1.0}) > \
        score_item(weighted, interests={"AI": 1.0, "Agent": 1.0})
    assert rank_items([disliked, liked])[0][0] is liked


def test_card_exercises_projects():
    card = make_card(_item())
    assert card["one_liner"] and len(card["exercises"]) == 4
    assert len(generate_exercises(_item())) == 4
    ideas = project_ideas(load_sample_items())
    assert len(ideas) == 3
    assert {i["kind"] for i in ideas} == {"工具型", "应用型", "学习型"}


def test_learning_path_sorted_by_difficulty():
    items = load_sample_items()
    path = learning_path(items, topic="AI")
    assert path and path[0]["step"] == 1
    order = {"入门": 0, "进阶": 1, "高级": 2}
    difficulties = [order[s["difficulty"]] for s in path]
    assert difficulties == sorted(difficulties)


def test_config_defaults_and_weights():
    config = load_config("/不存在的/config.json")
    assert config["sources"]["arxiv"]["enabled"] is True
    weights = interest_weights(config)
    assert weights["AI"] == 1.0
    example = load_config(Path(__file__).resolve().parents[1] / "config.example.json")
    assert example["sources"]["reddit"]["subreddits"]


def test_brief_contains_cards_and_projects():
    brief = render_brief(load_sample_items(), today="2026-12-12")
    assert "每日学习简报" in brief and "学习卡片" in brief
    assert "今日 3 个小项目建议" in brief and "学习路径" in brief


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
