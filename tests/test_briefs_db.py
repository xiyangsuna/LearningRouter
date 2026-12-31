"""简报数据库路线测试：briefs 表、入库函数、只读接口、公网模式、CORS。"""
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.site import (build_site_data, save_site_brief,
                                   shanghai_date)
from learn_signal_hub.storage import LearningStore
from learn_signal_hub.web import server as server_mod
from learn_signal_hub.models import LearningItem


def _save_sample(store):
    return store.save_brief(
        "2026-12-31", "# 每日学习简报 · 2026-12-31\n\n正文",
        top=[{"title": "项目A", "url": "https://example.com/a"}],
        job_radar=[{"skill": "AI", "mentions": 66}],
        generated_at="2026-12-30T22:42:27+00:00", source="test")


def test_briefs_roundtrip_and_overwrite():
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            saved = _save_sample(store)
            assert saved["date"] == "2026-12-31"
            assert saved["top"][0]["title"] == "项目A"
            assert saved["job_radar"][0]["skill"] == "AI"
            assert "正文" in saved["markdown"]
            store.save_brief("2026-12-30", "# 旧一天")
            store.save_brief("2026-12-31", "# 每日学习简报 · 2026-12-31\n\n新正文")
            assert "新正文" in store.get_brief("2026-12-31")["markdown"]
            listing = store.list_briefs()
            assert [b["date"] for b in listing] == ["2026-12-31", "2026-12-30"]
            assert "markdown" not in listing[0]          # 列表不带全文
            assert listing[0]["top_count"] == 0           # 覆盖后 top 清空
            assert store.get_brief("2026-01-01") is None
            assert store.get_brief("not-a-date") is None


def test_save_brief_rejects_bad_date():
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            for bad in ("2026-13-01", "2026/12/31", "", "2026-1-1"):
                try:
                    store.save_brief(bad, "x")
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"坏日期未拒绝：{bad}")


def test_shanghai_date_and_save_site_brief():
    # UTC 2026-12-30 22:42 = 上海 2026-12-31 06:42，简报日期必须是 12-31
    assert shanghai_date("2026-12-30T22:42:27+00:00") == "2026-12-31"
    assert shanghai_date("2026-12-30T10:00:00+00:00") == "2026-12-30"
    items = [LearningItem(title="Agent 教程", url="https://example.com/a",
                          source="rss", source_type="article",
                          summary="讲 Agent 基础。", tags=["AI", "Agent"],
                          heat=100, published_at="2026-12-30T00:00:00+00:00")]
    data = build_site_data(items, generated_at="2026-12-30T22:42:27+00:00")
    assert data["brief_date"] == "2026-12-31"
    assert "2026-12-31" in data["brief_markdown"].splitlines()[0]
    with tempfile.TemporaryDirectory() as td:
        with LearningStore(Path(td) / "t.db") as store:
            saved = save_site_brief(store, data)
            assert saved["date"] == "2026-12-31"
            assert saved["top"] and saved["top"][0]["title"] == "Agent 教程"


def _serve(store_db: Path, public: bool):
    old = os.environ.get(server_mod.PUBLIC_MODE_ENV)
    if public:
        os.environ[server_mod.PUBLIC_MODE_ENV] = "1"
    else:
        os.environ.pop(server_mod.PUBLIC_MODE_ENV, None)
    srv = server_mod.create_server("127.0.0.1", 0, store_db, config={},
                                   seed_sample=False)
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, old


def _get(srv, path, headers=None):
    url = f"http://127.0.0.1:{srv.server_address[1]}{path}"
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), resp.headers
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw), exc.headers
        except ValueError:
            return exc.code, {"raw": raw}, exc.headers


def _restore_env(old):
    if old is None:
        os.environ.pop(server_mod.PUBLIC_MODE_ENV, None)
    else:
        os.environ[server_mod.PUBLIC_MODE_ENV] = old


def test_briefs_api_and_public_mode():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "t.db"
        with LearningStore(db) as store:
            _save_sample(store)
        srv, old = _serve(db, public=True)
        try:
            code, body, headers = _get(srv, "/api/briefs",
                                       {"Origin": "https://xiyangsuna.github.io"})
            assert code == 200 and body["count"] == 1
            assert body["briefs"][0]["date"] == "2026-12-31"
            assert "markdown" not in body["briefs"][0]
            assert headers.get("Access-Control-Allow-Origin") == \
                "https://xiyangsuna.github.io"
            code, body, _ = _get(srv, "/api/briefs/2026-12-31")
            assert code == 200 and "正文" in body["brief"]["markdown"]
            assert body["brief"]["top"][0]["title"] == "项目A"
            # 日期不存在：200 友好空状态，不抛 500
            code, body, _ = _get(srv, "/api/briefs/2026-01-01")
            assert code == 200 and body["brief"] is None and body["message"]
            # 日期格式错误：400 友好 JSON
            code, body, _ = _get(srv, "/api/briefs/abc")
            assert code == 400 and body["brief"] is None
            # 健康检查开放
            code, body, _ = _get(srv, "/api/health")
            assert code == 200 and body["ok"] and body["public_mode"] is True
            # 公网模式：个人接口关闭
            for path in ("/api/items", "/api/stats", "/api/profile", "/api/brief"):
                code, body, _ = _get(srv, path)
                assert code == 403, (path, code)
            # 公网模式：POST 全关
            req = urllib.request.Request(
                f"http://127.0.0.1:{srv.server_address[1]}/api/state",
                data=b"{}", headers={"Content-Type": "application/json"},
                method="POST")
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("公网模式 POST 未被拒绝")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
        finally:
            srv.shutdown(); srv.server_close(); _restore_env(old)


def test_local_mode_still_open():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "t.db"
        with LearningStore(db) as store:
            _save_sample(store)
        srv, old = _serve(db, public=False)
        try:
            code, body, _ = _get(srv, "/api/stats")
            assert code == 200
            code, body, _ = _get(srv, "/api/health")
            assert code == 200 and body["public_mode"] is False
            code, body, _ = _get(srv, "/api/briefs")
            assert code == 200 and body["count"] == 1
        finally:
            srv.shutdown(); srv.server_close(); _restore_env(old)
