"""CLI 与 Web API 测试：真实启动本地服务并请求首页和接口。"""
import json
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.cli import main as cli_main
from learn_signal_hub.web.server import create_server


def test_cli_collect_list_search_brief_export(capsys=None):
    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "test.db")
        # 收藏文件指向临时目录，避免测试污染真实 data/favorites.json
        cfg = Path(tmp) / "config.json"
        cfg.write_text(json.dumps({"database": db, "sources": {"favorites": {
            "file": str(Path(tmp) / "favorites.json")}}}), encoding="utf-8")
        cfg = str(cfg)
        assert cli_main(["--config", cfg, "--db", db, "collect", "--sample"]) == 0
        assert cli_main(["--db", db, "list", "--limit", "3"]) == 0
        assert cli_main(["--db", db, "search", "Agent"]) == 0
        assert cli_main(["--config", cfg, "--db", db, "add", "https://example.com/new",
                         "--title", "新收藏", "--tags", "AI,Python"]) == 0
        brief = Path(tmp) / "brief.md"
        assert cli_main(["--db", db, "brief", "--output", str(brief)]) == 0
        assert "每日学习简报" in brief.read_text(encoding="utf-8")
        exported = Path(tmp) / "export.json"
        assert cli_main(["--db", db, "export", "--format", "json",
                         "--output", str(exported)]) == 0
        assert len(json.loads(exported.read_text(encoding="utf-8"))) >= 10
        path_out = Path(tmp) / "path.md"
        assert cli_main(["--db", db, "path", "--topic", "AI",
                         "--output", str(path_out)]) == 0
        assert "学习路径" in path_out.read_text(encoding="utf-8")


def _request(base, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.read().decode("utf-8")


def test_web_api_end_to_end():
    with tempfile.TemporaryDirectory() as tmp:
        server = create_server("127.0.0.1", 0, Path(tmp) / "web.db", seed_sample=True)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"
        try:
            status, html = _request(base, "/")
            assert status == 200 and "LearningRouter" in html
            _, body = _request(base, "/api/items?search=Agent")
            items = json.loads(body)["items"]
            assert items and "score" in items[0]
            item_id = items[0]["id"]
            _, body = _request(base, f"/api/items/{item_id}")
            assert json.loads(body)["card"]["exercises"]
            _, body = _request(base, f"/api/items/{item_id}/favorite", {"favorite": True})
            assert json.loads(body)["favorite"] is True
            _, body = _request(base, f"/api/items/{item_id}/read", {"read": True})
            assert json.loads(body)["read"] is True
            _, body = _request(base, f"/api/items/{item_id}/feedback", {"value": 1})
            assert json.loads(body)["feedback"] == 1
            status, _ = _request(base, f"/api/items/{item_id}/notes", {"body": "测试笔记"})
            assert status == 201
            _, body = _request(base, "/api/brief")
            assert "每日学习简报" in json.loads(body)["markdown"]
            _, body = _request(base, "/api/stats")
            assert json.loads(body)["total"] >= 10
            _, body = _request(base, "/api/path?topic=AI")
            assert json.loads(body)["path"]
            status, _ = _request(base, "/api/add",
                                 {"url": "https://example.com/from-web", "title": "网页收藏"})
            assert status == 201
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
