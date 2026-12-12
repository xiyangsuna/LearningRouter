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

from .models import LearningItem, item_type_for, platform_for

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
    platform TEXT DEFAULT '', item_type TEXT DEFAULT '',
    skills_json TEXT DEFAULT '[]', job_skills_json TEXT DEFAULT '[]',
    favorite INTEGER DEFAULT 0, read INTEGER DEFAULT 0,
    feedback INTEGER DEFAULT 0,
    completed INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
    favorite_at TEXT DEFAULT '', read_at TEXT DEFAULT '',
    completed_at TEXT DEFAULT '', skipped_at TEXT DEFAULT '',
    state_updated_at TEXT DEFAULT '',
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL REFERENCES items(id),
    body TEXT NOT NULL, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_source ON items(source);
CREATE INDEX IF NOT EXISTS idx_notes_item ON notes(item_id);
CREATE TABLE IF NOT EXISTS source_health (
    source TEXT PRIMARY KEY, last_ok_at TEXT, last_error TEXT,
    last_count INTEGER DEFAULT 0, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS job_signals (
    day TEXT NOT NULL, skill TEXT NOT NULL,
    mentions INTEGER DEFAULT 0, total INTEGER DEFAULT 0,
    PRIMARY KEY (day, skill)
);
CREATE TABLE IF NOT EXISTS user_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    role TEXT DEFAULT '',
    my_skills_json TEXT DEFAULT '[]',
    target_certs_json TEXT DEFAULT '[]',
    onboarded INTEGER DEFAULT 0,
    updated_at TEXT DEFAULT ''
);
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
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """旧库兼容迁移：给已存在的 items 表补全平台新列（幂等）。"""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(items)")}
        for name, ddl in (("platform", "TEXT DEFAULT ''"),
                          ("item_type", "TEXT DEFAULT ''"),
                          ("skills_json", "TEXT DEFAULT '[]'"),
                          ("job_skills_json", "TEXT DEFAULT '[]'"),
                          ("completed", "INTEGER DEFAULT 0"),
                          ("skipped", "INTEGER DEFAULT 0"),
                          ("favorite_at", "TEXT DEFAULT ''"),
                          ("read_at", "TEXT DEFAULT ''"),
                          ("completed_at", "TEXT DEFAULT ''"),
                          ("skipped_at", "TEXT DEFAULT ''"),
                          ("state_updated_at", "TEXT DEFAULT ''")):
            if name not in cols:
                self.conn.execute(f"ALTER TABLE items ADD COLUMN {name} {ddl}")
        # v1.3 学习状态时间戳回填：旧收藏/已读用 updated_at 作为最接近的状态时间
        self.conn.execute(
            "UPDATE items SET favorite_at=COALESCE(NULLIF(favorite_at,''), updated_at) "
            "WHERE favorite=1")
        self.conn.execute(
            "UPDATE items SET read_at=COALESCE(NULLIF(read_at,''), updated_at) "
            "WHERE read=1")
        self.conn.execute(
            "UPDATE items SET state_updated_at=COALESCE(NULLIF(state_updated_at,''), updated_at) "
            "WHERE favorite=1 OR read=1 OR feedback!=0")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_items_type ON items(item_type)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_items_platform ON items(platform)")
        # 回填迁移前旧行：item_type/platform 为空时按 source_type/source 推导落库，
        # 保证 stats 分组与 item_type 过滤对旧数据也正确
        rows = self.conn.execute(
            "SELECT id, source, source_type, item_type, platform FROM items "
            "WHERE item_type='' OR item_type IS NULL OR platform='' OR platform IS NULL").fetchall()
        for row in rows:
            self.conn.execute(
                "UPDATE items SET item_type=?, platform=? WHERE id=?",
                (row["item_type"] or item_type_for(row["source_type"] or "", row["source"] or ""),
                 row["platform"] or platform_for(row["source"] or ""), row["id"]))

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
            if normalized and item.item_type == "cert" and item.extra.get("code"):
                # 同一颁发机构页面挂多张证书（如 AI-102 退役/AI-103 在考共用微软证书页）：
                # 去重键按考试代码区分，两张证书分别入库不合并
                normalized = f"{normalized}::cert::{item.extra['code']}"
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
                    "heat=?, extra_json=?, platform=?, item_type=?, skills_json=?, "
                    "job_skills_json=?, favorite=MAX(favorite, ?), updated_at=? "
                    "WHERE id=?",
                    (item.title, item.url, item.source_type, item.summary,
                     item.author, item.author,
                     json.dumps(item.tags, ensure_ascii=False),
                     item.published_at, item.published_at, item.heat,
                     json.dumps(item.extra, ensure_ascii=False),
                     item.platform, item.item_type,
                     json.dumps(item.skills, ensure_ascii=False),
                     json.dumps(item.job_skills, ensure_ascii=False), favorite,
                     now, row["id"]))
                self.conn.commit()
                return False
            self.conn.execute(
                "INSERT INTO items (id, normalized_url, title, url, source, source_type, "
                "summary, author, tags_json, published_at, heat, extra_json, favorite, "
                "created_at, updated_at, platform, item_type, skills_json, job_skills_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item.id, normalized, item.title, item.url, item.source,
                 item.source_type, item.summary, item.author,
                 json.dumps(item.tags, ensure_ascii=False), item.published_at, item.heat,
                 json.dumps(item.extra, ensure_ascii=False), favorite, now, now,
                 item.platform, item.item_type,
                 json.dumps(item.skills, ensure_ascii=False),
                 json.dumps(item.job_skills, ensure_ascii=False)))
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
        data["skills"] = _loads(data.pop("skills_json", "[]"), [])
        data["job_skills"] = _loads(data.pop("job_skills_json", "[]"), [])
        data.setdefault("platform", "")
        data.setdefault("item_type", "")
        if not data["item_type"]:  # 迁移前旧行：按 source_type 推导，与模型层一致
            data["item_type"] = item_type_for(data.get("source_type") or "", data.get("source") or "")
        if not data["platform"]:
            data["platform"] = platform_for(data.get("source") or "")
        data["favorite"] = bool(data["favorite"])
        data["read"] = bool(data["read"])
        data["completed"] = bool(data.get("completed") or 0)
        data["skipped"] = bool(data.get("skipped") or 0)
        for key in ("favorite_at", "read_at", "completed_at", "skipped_at",
                    "state_updated_at"):
            data.setdefault(key, "")
        data["state"] = {
            "favorite": data["favorite"], "read": data["read"],
            "completed": data["completed"], "skipped": data["skipped"],
            "feedback": data.get("feedback", 0),
            "favorite_at": data["favorite_at"], "read_at": data["read_at"],
            "completed_at": data["completed_at"], "skipped_at": data["skipped_at"],
            "updated_at": data["state_updated_at"],
        }
        return data

    def _row_to_item(self, row: sqlite3.Row) -> LearningItem:
        d = self._row_to_dict(row)
        item = LearningItem(title=d["title"], url=d["url"], source=d["source"] or "",
                            source_type=d["source_type"] or "article",
                            summary=d["summary"] or "", author=d["author"] or "",
                            tags=d["tags"], published_at=d["published_at"] or "",
                            heat=d["heat"] or 0.0, extra=d["extra"],
                            platform=d.get("platform") or "",
                            item_type=d.get("item_type") or "",
                            skills=d.get("skills") or [],
                            job_skills=d.get("job_skills") or [])
        item.extra.update({"favorite": d["favorite"], "read": d["read"],
                           "completed": d["completed"], "skipped": d["skipped"],
                           "feedback": d["feedback"], "db_id": d["id"],
                           "state": d["state"],
                           "favorite_at": d["favorite_at"], "read_at": d["read_at"],
                           "completed_at": d["completed_at"],
                           "skipped_at": d["skipped_at"],
                           "state_updated_at": d["state_updated_at"]})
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
                   limit: int = 100, item_type: str = "", platform: str = "") -> list[dict]:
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
        if item_type:
            sql += " AND item_type=?"
            params.append(item_type)
        if platform:
            sql += " AND platform=?"
            params.append(platform)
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
        by_type = {r["item_type"]: r["c"] for r in self.conn.execute(
            "SELECT item_type, COUNT(*) c FROM items GROUP BY item_type")}
        by_platform = {r["platform"]: r["c"] for r in self.conn.execute(
            "SELECT platform, COUNT(*) c FROM items GROUP BY platform")}
        return {"total": self.count(), "by_source": by_source,
                "by_type": by_type, "by_platform": by_platform,
                "tags": dict(tags.most_common()),
                "favorites": self.conn.execute(
                    "SELECT COUNT(*) c FROM items WHERE favorite=1").fetchone()["c"],
                "read": self.conn.execute(
                    "SELECT COUNT(*) c FROM items WHERE read=1").fetchone()["c"],
                "completed": self.conn.execute(
                    "SELECT COUNT(*) c FROM items WHERE completed=1").fetchone()["c"],
                "skipped": self.conn.execute(
                    "SELECT COUNT(*) c FROM items WHERE skipped=1").fetchone()["c"],
                "notes": self.conn.execute("SELECT COUNT(*) c FROM notes").fetchone()["c"]}

    # ---------- 个人状态 ----------
    STATE_FIELDS = {"favorite": "favorite_at", "read": "read_at",
                    "completed": "completed_at", "skipped": "skipped_at"}

    def _set_field(self, item_id: str, field: str, value) -> bool:
        if field not in ("favorite", "read", "feedback"):  # 列名白名单，防注入
            raise ValueError(f"不允许更新的字段：{field}")
        with self._lock:
            cur = self.conn.execute(
                f"UPDATE items SET {field}=?, updated_at=? WHERE id=?",
                (value, _now(), item_id))
            self.conn.commit()
            return cur.rowcount > 0

    def set_state(self, item_id: str, state: str, value: bool = True,
                  at: str | None = None) -> bool:
        """设置学习状态：favorite/read/completed/skipped，带时间戳。

        completed 会同时标已读；skipped 会取消收藏，避免「既收藏又不感兴趣」。
        """
        state = str(state or "").strip().lower()
        aliases = {"fav": "favorite", "done": "completed", "complete": "completed",
                   "skip": "skipped", "ignore": "skipped"}
        state = aliases.get(state, state)
        if state not in self.STATE_FIELDS:
            raise ValueError(f"不允许的学习状态：{state}（可用 favorite/read/completed/skipped）")
        ts = at or _now()
        stamp_col = self.STATE_FIELDS[state]
        with self._lock:
            if value:
                sets = [f"{state}=1", f"{stamp_col}=?", "state_updated_at=?", "updated_at=?"]
                params: list = [ts, ts, ts]
                if state == "completed":
                    sets += ["read=1", "read_at=COALESCE(NULLIF(read_at,''), ?)"]
                    params.append(ts)
                if state == "skipped":
                    sets += ["favorite=0", "favorite_at=''"]
                cur = self.conn.execute(
                    f"UPDATE items SET {', '.join(sets)} WHERE id=?", (*params, item_id))
            else:
                cur = self.conn.execute(
                    f"UPDATE items SET {state}=0, {stamp_col}='', state_updated_at=?, "
                    "updated_at=? WHERE id=?", (ts, ts, item_id))
            self.conn.commit()
            return cur.rowcount > 0

    def set_favorite(self, item_id: str, value: bool = True) -> bool:
        return self.set_state(item_id, "favorite", value)

    def set_read(self, item_id: str, value: bool = True) -> bool:
        return self.set_state(item_id, "read", value)

    def set_completed(self, item_id: str, value: bool = True) -> bool:
        return self.set_state(item_id, "completed", value)

    def set_skipped(self, item_id: str, value: bool = True) -> bool:
        return self.set_state(item_id, "skipped", value)

    def set_feedback(self, item_id: str, value: int) -> bool:
        """value: 1 喜欢 / -1 不喜欢 / 0 取消。"""
        return self._set_field(item_id, "feedback", max(-1, min(1, int(value))))

    def find_item_ref(self, ref: str) -> dict | None:
        """按 id / URL / 规范化 URL 找条目（CLI/API 的 state 命令用）。"""
        ref = str(ref or "").strip()
        if not ref:
            return None
        with self._lock:
            found = self._get_locked(ref)
            if found:
                return found
            from .models import normalize_url
            normalized = normalize_url(ref)
            row = self.conn.execute(
                "SELECT id FROM items WHERE url=? OR normalized_url=? OR normalized_url=?",
                (ref, normalized, f"{normalized}::cert::%")).fetchone()
            if row is None and normalized:
                row = self.conn.execute(
                    "SELECT id FROM items WHERE normalized_url LIKE ? LIMIT 1",
                    (f"{normalized}::cert::%",)).fetchone()
            return self._get_locked(row["id"]) if row else None

    def state_map(self) -> dict[str, dict]:
        """全部非默认学习状态 {item_id: state}，推荐引擎用。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM items WHERE favorite=1 OR read=1 OR completed=1 "
                "OR skipped=1 OR feedback!=0").fetchall()
        return {r["id"]: self._row_to_dict(r)["state"] for r in rows}

    def state_counts(self) -> dict:
        stats = self.stats()
        return {"favorites": stats["favorites"], "read": stats["read"],
                "completed": stats["completed"], "skipped": stats["skipped"]}

    # ---------- 用户画像 ----------
    def get_profile(self) -> dict:
        with self._lock:
            row = self.conn.execute("SELECT * FROM user_profile WHERE id=1").fetchone()
        if not row:
            return {"role": "", "my_skills": [], "target_certs": [],
                    "onboarded": False, "updated_at": ""}
        return {"role": row["role"] or "",
                "my_skills": _loads(row["my_skills_json"], []),
                "target_certs": _loads(row["target_certs_json"], []),
                "onboarded": bool(row["onboarded"]),
                "updated_at": row["updated_at"] or ""}

    def set_profile(self, role=None, my_skills=None, target_certs=None,
                    onboarded: bool | None = None) -> dict:
        current = self.get_profile()
        def _clean(values):
            if values is None:
                return None
            if isinstance(values, str):
                values = [v.strip() for v in values.split(",")]
            return [str(v).strip() for v in values if str(v).strip()]
        profile = {
            "role": current["role"] if role is None else str(role or "").strip(),
            "my_skills": current["my_skills"] if my_skills is None else _clean(my_skills),
            "target_certs": (current["target_certs"] if target_certs is None
                             else _clean(target_certs)),
            "onboarded": current["onboarded"] if onboarded is None else bool(onboarded),
        }
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO user_profile (id, role, my_skills_json, target_certs_json, "
                "onboarded, updated_at) VALUES (1,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET role=excluded.role, "
                "my_skills_json=excluded.my_skills_json, "
                "target_certs_json=excluded.target_certs_json, "
                "onboarded=excluded.onboarded, updated_at=excluded.updated_at",
                (profile["role"], json.dumps(profile["my_skills"], ensure_ascii=False),
                 json.dumps(profile["target_certs"], ensure_ascii=False),
                 int(profile["onboarded"]), now))
            self.conn.commit()
        return {**profile, "updated_at": now}

    def export_state(self) -> dict:
        """导出画像 + 学习状态（与公网静态页 localStorage 导入格式一致）。"""
        states = []
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM items WHERE favorite=1 OR read=1 OR completed=1 "
                "OR skipped=1 OR feedback!=0 ORDER BY state_updated_at").fetchall()
        for row in rows:
            data = self._row_to_dict(row)
            states.append({"id": data["id"], "url": data["url"],
                           "title": data["title"], **data["state"]})
        return {"version": 1, "exported_at": _now(),
                "profile": self.get_profile(), "states": states}

    def import_state(self, payload: dict) -> dict:
        """导入 export_state 的 JSON；按 id/URL 匹配条目，匹配不上如实计数。"""
        if not isinstance(payload, dict):
            raise ValueError("状态导入文件必须是 JSON 对象")
        profile = payload.get("profile") or {}
        if isinstance(profile, dict) and profile:
            self.set_profile(role=profile.get("role"),
                             my_skills=profile.get("my_skills"),
                             target_certs=profile.get("target_certs"),
                             onboarded=profile.get("onboarded"))
        applied = missing = 0
        for entry in payload.get("states") or []:
            if not isinstance(entry, dict):
                continue
            found = self.find_item_ref(str(entry.get("id") or "")) or \
                self.find_item_ref(str(entry.get("url") or ""))
            if not found:
                missing += 1
                continue
            item_id = found["id"]
            for state in ("favorite", "read", "completed", "skipped"):
                if state in entry:
                    self.set_state(item_id, state, bool(entry[state]),
                                   at=str(entry.get(f"{state}_at") or "") or None)
            if "feedback" in entry:
                try:
                    self.set_feedback(item_id, int(entry["feedback"]))
                except (TypeError, ValueError):
                    pass
            applied += 1
        return {"applied": applied, "missing": missing}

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

    # ---------- 来源健康 / 岗位信号 ----------
    def record_source_health(self, source: str, ok: bool, count: int = 0,
                             error: str = "") -> None:
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO source_health (source, last_ok_at, last_error, last_count, updated_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET "
                "last_ok_at=CASE WHEN excluded.last_ok_at<>'' THEN excluded.last_ok_at ELSE source_health.last_ok_at END, "
                "last_error=excluded.last_error, last_count=excluded.last_count, "
                "updated_at=excluded.updated_at",
                (source, now if ok else "", "" if ok else str(error)[:500],
                 int(count), now))
            self.conn.commit()

    def source_health(self) -> list[dict]:
        with self._lock:
            rows = {r["source"]: dict(r) for r in self.conn.execute(
                "SELECT * FROM source_health")}
            counts = {r["source"]: r["c"] for r in self.conn.execute(
                "SELECT source, COUNT(*) c FROM items GROUP BY source")}
            latest = {r["source"]: r["m"] for r in self.conn.execute(
                "SELECT source, MAX(published_at) m FROM items GROUP BY source")}
        out = []
        for source in sorted(set(rows) | set(counts)):
            row = rows.get(source, {})
            out.append({"source": source, "items": counts.get(source, 0),
                        "last_ok_at": row.get("last_ok_at", ""),
                        "last_error": row.get("last_error", ""),
                        "last_count": row.get("last_count", 0),
                        "latest_published_at": latest.get(source, "") or "",
                        "healthy": not row.get("last_error")})
        return out

    def record_job_signals(self, day: str, counts, total: int) -> None:
        with self._lock:
            for skill, mentions in dict(counts).items():
                self.conn.execute(
                    "INSERT INTO job_signals (day, skill, mentions, total) VALUES (?,?,?,?) "
                    "ON CONFLICT(day, skill) DO UPDATE SET mentions=excluded.mentions, total=excluded.total",
                    (day, skill, int(mentions), int(total)))
            self.conn.commit()

    def update_item_extra(self, item_id: str, patch: dict) -> bool:
        """合并更新条目 extra（如存活检查结果），不覆盖其他字段。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT extra_json FROM items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return False
            extra = _loads(row["extra_json"], {})
            extra.update(patch or {})
            self.conn.execute("UPDATE items SET extra_json=?, updated_at=? WHERE id=?",
                              (json.dumps(extra, ensure_ascii=False), _now(), item_id))
            self.conn.commit()
            return True

    def backfill_job_signals(self) -> int:
        """按岗位发布日期回填 job_signals 历史（只用已存岗位条目，不补造）。

        返回回填的（天×技能）行数。无日期的岗位跳过。
        """
        from .skills import extract_job_skills
        buckets: dict[str, dict] = {}
        with self._lock:
            rows = self.conn.execute(
                "SELECT title, summary, published_at, job_skills_json FROM items "
                "WHERE item_type='job'").fetchall()
        for row in rows:
            day = str(row["published_at"] or "")[:10]
            if len(day) != 10:
                continue
            skills = _loads(row["job_skills_json"], []) or \
                extract_job_skills(f"{row['title']} {row['summary']}")
            bucket = buckets.setdefault(day, {"counts": Counter(), "total": 0})
            bucket["counts"].update(set(skills))
            bucket["total"] += 1
        written = 0
        for day, bucket in buckets.items():
            self.record_job_signals(day, bucket["counts"], bucket["total"])
            written += len(bucket["counts"])
        return written

    def job_radar_trend(self, days: int = 14, top_n: int = 12) -> dict:
        """job_signals 历史表 → 14 天趋势 {days, skills, delta7}（缺失日为 0）。"""
        from datetime import date, timedelta
        days = max(1, int(days))
        end = date.today()
        window = [end - timedelta(days=days - 1 - i) for i in range(days)]
        index = {d.isoformat(): i for i, d in enumerate(window)}
        series: dict[str, list[int]] = {}
        with self._lock:
            rows = self.conn.execute(
                "SELECT day, skill, mentions FROM job_signals WHERE day>=?",
                (window[0].isoformat(),)).fetchall()
        for row in rows:
            pos = index.get(row["day"])
            if pos is None:
                continue
            series.setdefault(row["skill"], [0] * days)[pos] = int(row["mentions"] or 0)
        top = sorted(series, key=lambda s: -sum(series[s]))[:max(1, int(top_n))]
        half = days // 2
        return {"days": [d.isoformat() for d in window],
                "skills": {s: series[s] for s in top},
                "delta7": {s: sum(series[s][half:]) - sum(series[s][:half]) for s in top}}

    def job_radar(self, days: int = 30, top_n: int = 12) -> list[dict]:
        """近 N 天岗位技能雷达；无历史表数据时回退到当前岗位条目现算。"""
        from datetime import date, timedelta
        from .skills import job_radar as _radar
        since = (date.today() - timedelta(days=max(1, int(days)))).isoformat()
        with self._lock:
            rows = self.conn.execute(
                "SELECT skill, SUM(mentions) m, MAX(total) t FROM job_signals "
                "WHERE day>=? GROUP BY skill ORDER BY m DESC LIMIT ?",
                (since, max(1, int(top_n)))).fetchall()
        if rows:
            total = max((r["t"] or 0) for r in rows) or 1
            return [{"skill": r["skill"], "mentions": r["m"],
                     "share": round(r["m"] / total, 3)} for r in rows]
        return _radar(self.all_learning_items(limit=1000), top_n=top_n)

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
