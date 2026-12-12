"""可移植性与新用户路径测试：OPML/书签 HTML/CSV、doctor/demo、人话报错。"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.cli import main as cli_main
from learn_signal_hub.config import load_config
from learn_signal_hub.models import LearningItem
from learn_signal_hub.portability import (parse_bookmarks_html, parse_opml,
                                         render_bookmarks_html, render_csv,
                                         render_opml)

OPML = """<?xml version="1.0"?><opml version="2.0"><body>
<outline text="技术"><outline type="rss" text="Blog" xmlUrl="https://example.com/feed.xml" htmlUrl="https://example.com/"/>
<outline type="rss" text="Dup" xmlUrl="https://example.com/feed.xml?utm_source=x"/></outline>
<outline type="rss" text="Bad" xmlUrl="javascript:alert(1)"/>
</body></opml>"""


def test_opml_parse_dedup_category_and_render_roundtrip():
    feeds = parse_opml(OPML)
    assert len(feeds) == 1 and feeds[0]["category"] == "技术"
    assert parse_opml(render_opml(feeds))[0]["xml_url"] == "https://example.com/feed.xml"
    try:
        parse_opml("<opml><body>")
        raise AssertionError("坏 XML 应报错")
    except ValueError as exc:
        assert "OPML" in str(exc)


def test_bookmarks_html_import_export_and_csv():
    rows = parse_bookmarks_html(
        '<!DOCTYPE NETSCAPE-Bookmark-file-1><DL><p>'
        '<DT><A HREF="https://example.com/a" TAGS="AI,Python">好文章</A>'
        '<DT><A HREF="javascript:alert(1)">bad</A></DL>')
    assert rows == [{"url": "https://example.com/a", "title": "好文章",
                     "summary": "", "tags": ["AI", "Python"], "note": ""}]
    item = LearningItem(title="标题<含>符号", url="https://example.com/a",
                        source="rss", summary="摘要", tags=["AI"])
    html = render_bookmarks_html([item])
    assert "javascript:" not in html and "&lt;含&gt;" in html
    assert parse_bookmarks_html(html)[0]["url"] == "https://example.com/a"
    assert render_csv([item]).splitlines()[1].startswith("https://example.com/a,")


def test_config_errors_are_human():
    # 库层宽容回退默认，CLI 层对显式 --config 人话报错
    assert load_config("/nonexistent/nope.json")["sources"]["arxiv"]["enabled"] is True
    assert cli_main(["--config", "/nonexistent/nope.json", "list"]) == 2
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "bad.json"; bad.write_text("{bad", encoding="utf-8")
        assert cli_main(["--config", str(bad), "list"]) == 2


def test_cli_doctor_demo_and_opml_flow():
    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "t.db")
        cfg = Path(tmp) / "config.json"
        opml = Path(tmp) / "subs.opml"; opml.write_text(OPML, encoding="utf-8")
        assert cli_main(["--db", db, "doctor"]) == 0
        assert cli_main(["--db", db, "demo", "--no-store", "--top-n", "2"]) == 0
        assert cli_main(["--config", str(cfg), "import-opml", str(opml), "--dry-run"]) == 0
        assert not cfg.exists()  # dry-run 不写文件
        assert cli_main(["--config", str(cfg), "import-opml", str(opml)]) == 0
        saved = json.loads(cfg.read_text(encoding="utf-8"))
        assert saved["sources"]["rss"]["feeds"] == ["https://example.com/feed.xml"]
        out = Path(tmp) / "out.opml"
        assert cli_main(["--config", str(cfg), "export-opml", "--output", str(out)]) == 0
        assert "example.com/feed.xml" in out.read_text(encoding="utf-8")
        assert cli_main(["import-opml", str(Path(tmp) / "nope.opml")]) == 2


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
