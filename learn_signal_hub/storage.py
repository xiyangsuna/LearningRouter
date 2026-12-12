"""SQLite 持久化：学习条目、收藏、已读、笔记、反馈（喜欢/不喜欢）。

标准库 sqlite3，零安装。入库按规范化 URL / 内容哈希去重，
重复采集只更新热度等字段，不覆盖你的收藏/已读/笔记/反馈。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .models import LearningItem

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "learning_router.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    normalized_url TEXT UNIQUE,
    title TEXT NOT NULL, url TEXT NOT NULL,
    source TEXT, source_type TEXT, summary TEXT, author TEXT,
    tags_json TEXT DEFAULT '[]', published_at TEXT,
    heat REAL DEFAULT 0, extra_json TEXT DEFAULT '{}',
    favorite INTEGER DEFAULT 0, read INTEGER DEFAULT 0,
    feedback INTEGER DEFAULT 0,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL REFERENCES items(id),
    body TEXT NOT NULL, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source);
CREATE INDEX IF NOT EXISTS idx_notes_item ON notes(item_id);
"""


def _loads(raw, default):
    try:
        value = json.loads(raw or "")
    except (ValueError, TypeError):
        return default
    return value if isinstance(value, type(default)) else default


def _escape_like(text: str) -> str:
    """转义 LIKE 通配符，让搜索 %/_ 按字面匹配而不是匹配全部。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LearningStore:
    def __init__(self, db_path: str | Path = DEFAULT_DB):
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        # Web 服务是多线程的，单连接共用必须串行化，否则并发写会互相干扰
        self._lock = threading.RLock()
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "LearningStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------- 入库 / 去重 ----------
    def upsert_item(self, item: LearningItem) -> bool:
        """插入或更新一条。返回 True 表示新增，False 表示已存在（去重命中）。

        无 URL 的条目只按 id 匹配，normalized_url 存 NULL，避免空字符串
        唯一约束把互不相关的无链接条目互相覆盖。
        """
        with self._lock:
            normalized = item.normalized_url or None
            if normalized:
                row = self.conn.execute(
                    "SELECT id FROM items WHERE id=? OR normalized_url=?",
                    (item.id, normalized)).fetchone()
            else:
                row = self.conn.execute(
                    "SELECT id FROM items WHERE id=?", (item.id,)).fetchone()
            now = _now()
            favorite = 1 if item.extra.get("favorite") or item.source == "favorites" else 0
            if row:
                # 更新内容字段并保留收藏/已读/笔记/反馈；新采集标了收藏时同步置位
                self.conn.execute(
                    "UPDATE items SET title=?, url=?, source_type=?, summary=?, "
                    "author=CASE WHEN ?<>'' THEN ? ELSE author END, tags_json=?, "
                    "published_at=CASE WHEN ?<>'' THEN ? ELSE published_at END, "
                    "heat=?, extra_json=?, favorite=MAX(favorite, ?), updated_at=? "
                    "WHERE id=?",
                    (item.title, item.url, item.source_type, item.summary,
                     item.author, item.author,
                     json.dumps(item.tags, ensure_ascii=False),
                     item.published_at, item.published_at, item.heat,
                     json.dumps(item.extra, ensure_ascii=False), favorite,
                     now, row["id"]))
                self.conn.commit()
                return False
            self.conn.execute(
                "INSERT INTO items (id, normalized_url, title, url, source, source_type, "
                "summary, author, tags_json, published_at, heat, extra_json, favorite, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item.id, normalized, item.title, item.url, item.source,
                 item.source_type, item.summary, item.author,
                 json.dumps(item.tags, ensure_ascii=False), item.published_at, item.heat,
                 json.dumps(item.extra, ensure_ascii=False), favorite, now, now))
            self.conn.commit()
            return True

    def upsert_items(self, items: list[LearningItem]) -> dict:
        inserted = sum(1 for i in items if self.upsert_item(i))
        return {"inserted": inserted, "updated": len(items) - inserted, "total": len(items)}

    # ---------- 查询 ----------
    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        data = dict(row)
        data["tags"] = _loads(data.pop("tags_json"), [])
        data["extra"] = _loads(data.pop("extra_json"), {})
        data["favorite"] = bool(data["favorite"])
        data["read"] = bool(data["read"])
        return data

    def _row_to_item(self, row: sqlite3.Row) -> LearningItem:
        d = self._row_to_dict(row)
        item = LearningItem(title=d["title"], url=d["url"], source=d["source"] or "",
                            source_type=d["source_type"] or "article",
                            summary=d["summary"] or "", author=d["author"] or "",
                            tags=d["tags"], published_at=d["published_at"] or "",
                            heat=d["heat"] or 0.0, extra=d["extra"])
        item.extra.update({"favorite": d["favorite"], "read": d["read"],
                           "feedback": d["feedback"], "db_id": d["id"]})
        return item

    def get(self, item_id: str) -> dict | None:
        with self._lock:
            return self._get_locked(item_id)

    def _get_locked(self, item_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if not row:
            return None
        data = self._row_to_dict(row)
        data["notes"] = self.list_notes(item_id)
        return data

    def list_items(self, search: str = "", tag: str = "", source: str = "",
                   favorite: bool | None = None, read: bool | None = None,
                   limit: int = 100) -> list[dict]:
        if limit is not None and int(limit) <= 0:
            return []
        sql, params = "SELECT * FROM items WHERE 1=1", []
        if search:
            sql += (" AND (title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\'"
                    " OR author LIKE ? ESCAPE '\\')")
            params += [f"%{_escape_like(search)}%"] * 3
        if tag:
            sql += " AND tags_json LIKE ? ESCAPE '\\'"
            params.append(f'%"{_escape_like(tag)}"%')
        if source:
            sql += " AND source=?"
            params.append(source)
        if favorite is not None:
            sql += " AND favorite=?"; params.append(int(favorite))
        if read is not None:
            sql += " AND read=?"; params.append(int(read))
        sql += " ORDER BY heat DESC, published_at DESC LIMIT ?"
        params.append(max(1, min(1000, int(limit))))
        with self._lock:
            return [self._row_to_dict(r) for r in self.conn.execute(sql, params)]

    def all_learning_items(self, limit: int = 500) -> list[LearningItem]:
        limit = max(1, min(5000, int(limit)))
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM items ORDER BY heat DESC LIMIT ?", (limit,)).fetchall()
        return [self._row_to_item(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            return self.conn.execute("SELECT COUNT(*) c FROM items").fetchone()["c"]

    def stats(self) -> dict:
        with self._lock:
            return self._stats_locked()

    def _stats_locked(self) -> dict:
        by_source = {r["source"]: r["c"] for r in self.conn.execute(
            "SELECT source, COUNT(*) c FROM items GROUP BY source")}
        tags: Counter = Counter()
        for r in self.conn.execute("SELECT tags_json FROM items"):
            tags.update(_loads(r["tags_json"], []))
        return {"total": self.count(), "by_source": by_source,
                "tags": dict(tags.most_common()),
                "favorites": self.conn.execute(
                    "SELECT COUNT(*) c FROM items WHERE favorite=1").fetchone()["c"],
                "read": self.conn.execute(
                    "SELECT COUNT(*) c FROM items WHERE read=1").fetchone()["c"],
                "notes": self.conn.execute("SELECT COUNT(*) c FROM notes").fetchone()["c"]}

    # ---------- 个人状态 ----------
    def _set_field(self, item_id: str, field: str, value) -> bool:
        if field not in ("favorite", "read", "feedback"):  # 列名白名单，防注入
            raise ValueError(f"不允许更新的字段：{field}")
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE items SET {field}=?, updated_at=? WHERE id=?",
                (value, _now(), item_id))
            self.conn.commit()
            return cur.rowcount > 0

    def set_favorite(self, item_id: str, value: bool = True) -> bool:
        return self._set_field(item_id, "favorite", int(value))

    def set_read(self, item_id: str, value: bool = True) -> bool:
        return self._set_field(item_id, "read", int(value))

    def set_feedback(self, item_id: str, value: int) -> bool:
        """value: 1 喜欢 / -1 不喜欢 / 0 取消。"""
        return self._set_field(item_id, "feedback", max(-1, min(1, int(value))))

    def add_note(self, item_id: str, body: str) -> dict | None:
        body = str(body or "").strip()
        if not body:
            return None
        with self._lock:
            if not self._get_locked(item_id):
                return None
            cur = self.conn.execute(
                "INSERT INTO notes (item_id, body, created_at) VALUES (?,?,?)",
                (item_id, body, _now()))
            self.conn.commit()
            return {"id": cur.lastrowid, "item_id": item_id, "body": body}

    def list_notes(self, item_id: str) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM notes WHERE item_id=? ORDER BY id", (item_id,))]

    # ---------- 个人化信号 ----------
    def personal_tag_weights(self) -> dict[str, float]:
        """由收藏(+1)、喜欢(+1.5)、不喜欢(-1.5)、已读(+0.3) 推导标签权重。"""
        weights: Counter = Counter()
        with self._lock:
            rows = self.conn.execute(
                "SELECT tags_json, favorite, read, feedback FROM items "
                "WHERE favorite=1 OR read=1 OR feedback!=0").fetchall()
        for r in rows:
            delta = (1.0 if r["favorite"] else 0) + (0.3 if r["read"] else 0) \
                + 1.5 * (r["feedback"] or 0)
            for tag in _loads(r["tags_json"], []):
                weights[tag] += delta
        return dict(weights)
