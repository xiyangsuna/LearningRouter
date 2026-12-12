"""本地 Web 服务 + JSON API（Python 标准库 http.server，零安装）。

路由：
  GET  /                              仪表盘页面
  GET  /api/items?search=&tag=&source=&favorite=1&read=0&limit=50
  GET  /api/items/<id>                详情（含笔记、学习卡片）
  POST /api/items/<id>/favorite       {"favorite": true}
  POST /api/items/<id>/read           {"read": true}
  POST /api/items/<id>/feedback       {"value": 1|-1|0}
  POST /api/items/<id>/notes          {"body": "笔记内容"}
  GET  /api/brief                     每日简报（Markdown + 排名）
  GET  /api/stats /api/tags           统计与标签
  GET  /api/path?topic=AI             学习路径
  POST /api/collect                   {"sample": true} 采集并入库
  POST /api/add                       {"url":..., "title":...} 手动添加收藏
只绑定本机使用；不要把这个开发服务器直接暴露到公网。
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from ..collectors import collect_all
from ..config import interest_weights, load_config
from ..models import LearningItem
from ..pipeline.daily_brief import render_brief
from ..pipeline.learning import learning_path, make_card
from ..pipeline.scoring import rank_items
from ..storage import DEFAULT_DB, LearningStore

STATIC = Path(__file__).resolve().parent / "static" / "index.html"


def make_handler(store: LearningStore, config: dict):
    weights = interest_weights(config)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # 保持终端干净
            pass

        def _send(self, code: int, body, content_type="application/json; charset=utf-8"):
            raw = body if isinstance(body, bytes) else (
                json.dumps(body, ensure_ascii=False).encode("utf-8")
                if content_type.startswith("application/json")
                else str(body).encode("utf-8"))
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return {}

        def _ranked_dicts(self, items):
            personal = store.personal_tag_weights()
            ranked = rank_items(items, weights, personal_weights=personal)
            out = []
            for item, score in ranked:
                data = item.to_dict()
                data["score"] = score
                data["favorite"] = bool(item.extra.get("favorite"))
                data["read"] = bool(item.extra.get("read"))
                data["feedback"] = item.extra.get("feedback", 0)
                out.append(data)
            return out

        def do_GET(self):
            parsed = urlparse(self.path)
            path, query = parsed.path, {k: v[0] for k, v in parse_qs(parsed.query).items()}
            if path in ("/", "/index.html"):
                if STATIC.exists():
                    return self._send(200, STATIC.read_bytes(), "text/html; charset=utf-8")
                return self._send(200, "<h1>LearningRouter</h1>", "text/html; charset=utf-8")
            if path == "/api/items":
                rows = store.list_items(
                    search=query.get("search", ""), tag=query.get("tag", ""),
                    source=query.get("source", ""),
                    favorite=(query["favorite"] == "1") if "favorite" in query else None,
                    read=(query["read"] == "1") if "read" in query else None,
                    limit=int(query.get("limit", 100)))
                items = []
                for row in rows:
                    item = LearningItem.from_dict(row)
                    item.extra.update({"favorite": row["favorite"], "read": row["read"],
                                       "feedback": row["feedback"]})
                    items.append(item)
                return self._send(200, {"items": self._ranked_dicts(items),
                                        "total": len(items)})
            if path.startswith("/api/items/"):
                item_id = unquote(path.split("/")[3])
                data = store.get(item_id)
                if not data:
                    return self._send(404, {"error": "条目不存在"})
                data["card"] = make_card(LearningItem.from_dict(data))
                return self._send(200, data)
            if path == "/api/brief":
                items = store.all_learning_items()
                personal = store.personal_tag_weights()
                return self._send(200, {
                    "markdown": render_brief(items, weights, personal_weights=personal),
                    "items": self._ranked_dicts(items)[:10]})
            if path == "/api/stats":
                return self._send(200, store.stats())
            if path == "/api/tags":
                return self._send(200, {"tags": store.stats()["tags"]})
            if path == "/api/path":
                return self._send(200, {"path": learning_path(
                    store.all_learning_items(), topic=query.get("topic", ""),
                    interests=list(weights))})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._body_json()
            if path == "/api/collect":
                items, errors = collect_all(config, sources=body.get("sources"),
                                            sample=bool(body.get("sample")))
                result = store.upsert_items(items)
                return self._send(200, {**result, "errors": errors})
            if path == "/api/add":
                if not body.get("url"):
                    return self._send(400, {"error": "缺少 url"})
                item = LearningItem(title=body.get("title") or body["url"], url=body["url"],
                                    source="favorites", summary=body.get("summary", ""),
                                    tags=body.get("tags") or [], extra={"favorite": True})
                store.upsert_item(item)
                store.set_favorite(item.id, True)
                return self._send(201, store.get(item.id))
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "items"]:
                item_id, action = unquote(parts[2]), parts[3]
                if not store.get(item_id):
                    return self._send(404, {"error": "条目不存在"})
                if action == "favorite":
                    store.set_favorite(item_id, bool(body.get("favorite", True)))
                elif action == "read":
                    store.set_read(item_id, bool(body.get("read", True)))
                elif action == "feedback":
                    store.set_feedback(item_id, int(body.get("value", 0)))
                elif action == "notes":
                    note = store.add_note(item_id, str(body.get("body", "")).strip())
                    return self._send(201, note)
                else:
                    return self._send(404, {"error": "未知操作"})
                return self._send(200, store.get(item_id))
            return self._send(404, {"error": "not found"})

    return Handler


def create_server(host: str = "127.0.0.1", port: int = 8000,
                  db_path: str | Path = DEFAULT_DB,
                  config: dict | None = None, seed_sample: bool = False) -> ThreadingHTTPServer:
    config = config or load_config()
    store = LearningStore(db_path)
    if seed_sample and store.count() == 0:
        from ..pipeline.daily_brief import load_sample_items
        store.upsert_items(load_sample_items())
    server = ThreadingHTTPServer((host, port), make_handler(store, config))
    server.store = store  # type: ignore[attr-defined]
    return server


def serve(host: str = "127.0.0.1", port: int = 8000, db_path: str | Path = DEFAULT_DB,
          config: dict | None = None, seed_sample: bool = True) -> int:
    server = create_server(host, port, db_path, config, seed_sample=seed_sample)
    print(f"LearningRouter 已启动：http://{host}:{port}/  （Ctrl+C 停止）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve())
