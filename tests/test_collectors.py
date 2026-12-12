"""全部采集器离线样例测试。可 pytest 运行，也可直接运行本文件。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.collectors import SOURCE_NAMES, collect_all
from learn_signal_hub.collectors import arxiv, favorites, hackernews, reddit, v2ex, video


def test_arxiv_sample():
    items = arxiv.sample_items()
    assert len(items) == 2
    assert items[0].source == "arxiv" and items[0].source_type == "paper"
    assert "Paper" in items[0].tags and items[0].author


def test_hackernews_sample():
    items = hackernews.sample_items()
    assert len(items) == 2
    assert items[0].heat == 342
    assert items[1].url.startswith("https://news.ycombinator.com/item?id=")


def test_v2ex_sample():
    items = v2ex.sample_items()
    assert len(items) == 2 and items[0].source == "v2ex" and items[0].published_at


def test_reddit_sample():
    items = reddit.sample_items()
    assert len(items) == 2 and items[0].extra["subreddit"] == "MachineLearning"


def test_video_sample_metadata_only():
    items = video.sample_items()
    assert len(items) == 2
    assert {i.source for i in items} == {"youtube", "bilibili"}
    assert all(i.source_type == "video" for i in items)


def test_subtitle_summary():
    result = video.summarize_subtitle_text(
        "今天讲 Agent 的工具调用。工具调用让大模型能使用外部工具。记忆模块负责保存上下文。")
    assert result["one_liner"] and result["key_points"]


def test_favorites_add_list_import():
    with tempfile.TemporaryDirectory() as tmp:
        fav = Path(tmp) / "favorites.json"
        favorites.add_favorite("https://example.com/a", "文章 A", tags=["AI"], path=fav)
        favorites.add_favorite("https://example.com/a", "文章 A 更新", path=fav)  # 同 URL 覆盖
        assert len(favorites.list_favorites(fav)) == 1
        imp = Path(tmp) / "import.txt"
        imp.write_text("https://example.com/b\nhttps://example.com/c\n不是链接\n", encoding="utf-8")
        assert favorites.import_favorites(imp, path=fav) == 2
        assert len(favorites.list_favorites(fav)) == 3
        rows = favorites.parse_import_text('[{"url":"https://example.com/d","title":"D"}]')
        assert rows[0]["title"] == "D"


def test_collect_all_sample_covers_all_sources():
    items, errors = collect_all(sample=True)
    assert not errors
    sources = {i.source for i in items}
    assert {"github", "arxiv", "hackernews", "v2ex", "reddit",
            "youtube", "bilibili", "favorites", "huggingface", "mcp_registry",
            "producthunt", "courses", "jobs", "certs", "github_releases",
            "models"} <= sources
    assert len(items) >= 60
    assert set(SOURCE_NAMES) == {"github", "rss", "arxiv", "hackernews",
                                 "v2ex", "reddit", "video", "favorites",
                                 "huggingface", "mcp_registry", "producthunt",
                                 "courses", "jobs", "certs", "github_releases",
                                 "models"}
    # 八类信息全部覆盖
    assert {i.item_type for i in items} == {"news", "paper", "project", "course",
                                            "cert", "job", "tool", "video"}


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
