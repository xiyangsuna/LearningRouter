"""公网静态站点测试：生成器输出结构、相对路径、私人数据不外泄、工作流防循环。"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.cli import main as cli_main
from learn_signal_hub.models import LearningItem
from learn_signal_hub.site import build_site, build_site_data, public_items

ROOT = Path(__file__).resolve().parents[1]


def _items():
    return [
        LearningItem(title="Agent 入门教程", url="https://example.com/agent",
                     source="rss", source_type="article", summary="讲 Agent 基础。适合新手。",
                     tags=["AI", "Agent"], heat=100, published_at="2026-12-12T00:00:00+00:00"),
        LearningItem(title="我的私人收藏", url="https://example.com/secret",
                     source="favorites", summary="私人笔记不应上公网", tags=["AI"],
                     extra={"note": "私人笔记", "favorite": True}),
    ]


def test_public_items_exclude_favorites():
    items = public_items(_items())
    assert len(items) == 1 and items[0].source == "rss"


def test_site_data_structure_and_no_private_fields():
    data = build_site_data(_items(), data_source="离线样例",
                           generated_at="2026-12-12T00:00:00+00:00")
    assert data["generated_at"] and data["data_source"] == "离线样例"
    assert data["stats"]["total"] == 1
    assert data["stats"]["sources"] == {"rss": 1}
    card = data["items"][0]
    for field in ("id", "title", "url", "source", "tags", "difficulty", "score",
                  "one_liner", "why", "key_points"):
        assert field in card, field
    assert "extra" not in card and "note" not in card
    assert "私人" not in json.dumps(data, ensure_ascii=False)
    assert data["brief_top"] and data["brief_markdown"]
    assert data["project_ideas"] and data["path"]


def test_build_site_writes_index_data_nojekyll_relative_path():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "docs"
        result = build_site(sample=True, out_dir=out)
        assert result["total"] > 0
        index = (out / "index.html").read_text(encoding="utf-8")
        assert 'fetch("data.json")' in index          # 相对路径，子路径部署可用
        assert 'fetch("/data.json")' not in index
        assert "localStorage" in index                # 收藏/已读存访客浏览器
        assert "LearningRouter" in index
        assert (out / ".nojekyll").exists()
        data = json.loads((out / "data.json").read_text(encoding="utf-8"))
        assert data["stats"]["total"] == result["total"] == len(data["items"])
        assert all(i["source"] != "favorites" for i in data["items"])


def test_cli_build_site_sample():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "docs"
        db = str(Path(tmp) / "test.db")
        assert cli_main(["--db", db, "build-site", "--sample", "--out", str(out)]) == 0
        assert (out / "index.html").exists() and (out / "data.json").exists()


def test_workflow_hourly_and_no_self_trigger_loop():
    wf = (ROOT / ".github" / "workflows" / "update-site.yml").read_text(encoding="utf-8")
    assert 'cron: "0 * * * *"' in wf                 # 每小时自动更新
    assert "workflow_dispatch" in wf                 # 可手动触发
    assert "contents: write" in wf
    assert "concurrency:" in wf
    assert "[skip ci]" in wf                         # 防自触发循环
    assert "docs/data.json" in wf and "paths-ignore" in wf
    assert "build-site" in wf
    assert "github-actions[bot]" in wf


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print(f"PASS {name}")
    print("全部 5 个测试通过")
