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
    review_interval_idx INTEGER DEFAULT 0,
    review_due_at TEXT DEFAULT '', review_last_at TEXT DEFAULT '',
    review_count INTEGER DEFAULT 0, review_lapses INTEGER DEFAULT 0,
    review_last_result TEXT DEFAULT '',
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
    day TEXT NOT NULL, skill TEXT NOT NULL, region TEXT NOT NULL DEFAULT 'overseas',
    mentions INTEGER DEFAULT 0, total INTEGER DEFAULT 0,
    PRIMARY KEY (day, skill, region)
);
CREATE TABLE IF NOT EXISTS user_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    role TEXT DEFAULT '',
    my_skills_json TEXT DEFAULT '[]',
    target_certs_json TEXT DEFAULT '[]',
    self_ratings_json TEXT DEFAULT '{}',
    onboarded INTEGER DEFAULT 0,
    updated_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS source_health_history (
    day TEXT NOT NULL, source TEXT NOT NULL,
    attempts INTEGER DEFAULT 0, successes INTEGER DEFAULT 0,
    items INTEGER DEFAULT 0, latency_ms REAL DEFAULT 0,
    error TEXT DEFAULT '', updated_at TEXT DEFAULT '',
    PRIMARY KEY (day, source)
);
CREATE TABLE IF NOT EXISTS item_texts (
    item_id TEXT PRIMARY KEY REFERENCES items(id),
    status TEXT DEFAULT '', text TEXT DEFAULT '',
    blocks_json TEXT DEFAULT '[]', title TEXT DEFAULT '',
    chars INTEGER DEFAULT 0, reason TEXT DEFAULT '',
    fetched_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS briefs (
    date TEXT PRIMARY KEY,
    generated_at TEXT DEFAULT '',
    title TEXT DEFAULT '',
    top_json TEXT DEFAULT '[]',
    job_radar_json TEXT DEFAULT '[]',
    markdown TEXT DEFAULT '',
    source TEXT DEFAULT '',
    created_at TEXT DEFAULT '', updated_at TEXT DEFAULT ''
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


REVIEW_INTERVAL_DAYS = (1, 3, 7, 14, 30)


def _parse_ts(value: str | None) -> datetime:
    text = str(value or "").strip()
    if text:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _review_due(from_ts: str, interval_idx: int) -> str:
    from datetime import timedelta
    idx = max(0, min(len(REVIEW_INTERVAL_DAYS) - 1, int(interval_idx)))
    return (_parse_ts(from_ts) + timedelta(days=REVIEW_INTERVAL_DAYS[idx])).isoformat()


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
                          ("state_updated_at", "TEXT DEFAULT ''"),
                          ("review_interval_idx", "INTEGER DEFAULT 0"),
                          ("review_due_at", "TEXT DEFAULT ''"),
                          ("review_last_at", "TEXT DEFAULT ''"),
                          ("review_count", "INTEGER DEFAULT 0"),
                          ("review_lapses", "INTEGER DEFAULT 0"),
                          ("review_last_result", "TEXT DEFAULT ''")):
            if name not in cols:
                self.conn.execute(f"ALTER TABLE items ADD COLUMN {name} {ddl}")
        profile_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(user_profile)")}
        if "self_ratings_json" not in profile_cols:
            self.conn.execute(
                "ALTER TABLE user_profile ADD COLUMN self_ratings_json TEXT DEFAULT '{}'")
        signal_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(job_signals)")}
        if "region" not in signal_cols:
            # v1.5 前岗位源只有海外源，旧信号整体归海外；重建表换复合主键。
            self.conn.execute("ALTER TABLE job_signals RENAME TO job_signals_old")
            self.conn.execute(
                "CREATE TABLE job_signals (day TEXT NOT NULL, skill TEXT NOT NULL, "
                "region TEXT NOT NULL DEFAULT 'overseas', mentions INTEGER DEFAULT 0, "
                "total INTEGER DEFAULT 0, PRIMARY KEY (day, skill, region))")
            self.conn.execute(
                "INSERT OR REPLACE INTO job_signals (day, skill, region, mentions, total) "
                "SELECT day, skill, 'overseas', mentions, total FROM job_signals_old")
            self.conn.execute("DROP TABLE job_signals_old")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS source_health_history ("
            "day TEXT NOT NULL, source TEXT NOT NULL, attempts INTEGER DEFAULT 0, "
            "successes INTEGER DEFAULT 0, items INTEGER DEFAULT 0, "
            "latency_ms REAL DEFAULT 0, error TEXT DEFAULT '', updated_at TEXT DEFAULT '', "
            "PRIMARY KEY (day, source))")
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
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS item_texts ("
            "item_id TEXT PRIMARY KEY REFERENCES items(id), status TEXT DEFAULT '', "
            "text TEXT DEFAULT '', blocks_json TEXT DEFAULT '[]', title TEXT DEFAULT '', "
            "chars INTEGER DEFAULT 0, reason TEXT DEFAULT '', fetched_at TEXT DEFAULT '')")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS briefs ("
            "date TEXT PRIMARY KEY, generated_at TEXT DEFAULT '', "
            "title TEXT DEFAULT '', top_json TEXT DEFAULT '[]', "
            "job_radar_json TEXT DEFAULT '[]', markdown TEXT DEFAULT '', "
            "source TEXT DEFAULT '', created_at TEXT DEFAULT '', "
            "updated_at TEXT DEFAULT '')")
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
                    "state_updated_at", "review_due_at", "review_last_at",
                    "review_last_result"):
            data.setdefault(key, "")
        for key in ("review_interval_idx", "review_count", "review_lapses"):
            data[key] = int(data.get(key) or 0)
        data["state"] = {
            "favorite": data["favorite"], "read": data["read"],
            "completed": data["completed"], "skipped": data["skipped"],
            "feedback": data.get("feedback", 0),
            "favorite_at": data["favorite_at"], "read_at": data["read_at"],
            "completed_at": data["completed_at"], "skipped_at": data["skipped_at"],
            "updated_at": data["state_updated_at"],
            "review": {
                "interval_idx": data["review_interval_idx"],
                "due_at": data["review_due_at"],
                "last_at": data["review_last_at"],
                "count": data["review_count"],
                "lapses": data["review_lapses"],
                "last_result": data["review_last_result"],
            },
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
                   limit: int = 100, item_type: str = "", platform: str = "",
                   include_archived: bool = True) -> list[dict]:
        if limit is not None and int(limit) <= 0:
            return []
        sql, params = "SELECT items.* FROM items WHERE 1=1", []
        if search:
            # 搜索覆盖标题/摘要/作者 + 已抓全文（item_texts），离线阅读可搜正文
            sql += (" AND (items.title LIKE ? ESCAPE '\\' OR items.summary LIKE ? ESCAPE '\\'"
                    " OR items.author LIKE ? ESCAPE '\\'"
                    " OR EXISTS (SELECT 1 FROM item_texts WHERE item_texts.item_id=items.id"
                    " AND item_texts.text LIKE ? ESCAPE '\\'))")
            params += [f"%{_escape_like(search)}%"] * 4
        if not include_archived:
            from .pipeline.quality import ARCHIVE_DAYS
            sql += (" AND NOT (items.item_type NOT IN ('course','cert')"
                    " AND items.published_at<>''"
                    " AND julianday('now') - julianday(items.published_at) > ?)")
            params.append(ARCHIVE_DAYS)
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
                    # 学完即入 SRS：第 1 档 1 天后到期；重复标学完不重置已在进行的复习周期。
                    sets += ["review_interval_idx=CASE WHEN review_due_at='' THEN 0 ELSE review_interval_idx END",
                             "review_due_at=CASE WHEN review_due_at='' THEN ? ELSE review_due_at END"]
                    params.append(_review_due(ts, 0))
                if state == "skipped":
                    sets += ["favorite=0", "favorite_at=''"]
                cur = self.conn.execute(
                    f"UPDATE items SET {', '.join(sets)} WHERE id=?", (*params, item_id))
            else:
                extra_sets = ""
                if state == "completed":
                    extra_sets = ", review_due_at='', review_last_result=''"
                cur = self.conn.execute(
                    f"UPDATE items SET {state}=0, {stamp_col}='', state_updated_at=?, "
                    f"updated_at=?{extra_sets} WHERE id=?", (ts, ts, item_id))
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

    def record_review(self, item_id: str, remembered: bool,
                      at: str | None = None) -> dict | None:
        """记录一次 SRS 复习：记得进下一档，忘了回 1 天并记 lapse。"""
        ts = at or _now()
        with self._lock:
            row = self.conn.execute(
                "SELECT completed, review_interval_idx FROM items WHERE id=?",
                (item_id,)).fetchone()
            if not row:
                return None
            if not row["completed"]:
                raise ValueError("只有学完的条目才能复习")
            idx = int(row["review_interval_idx"] or 0)
            if remembered:
                next_idx = min(idx + 1, len(REVIEW_INTERVAL_DAYS) - 1)
                result = "remembered"
                lapse_sql = "review_lapses=review_lapses"
            else:
                next_idx = 0
                result = "forgot"
                lapse_sql = "review_lapses=review_lapses+1"
            self.conn.execute(
                "UPDATE items SET review_interval_idx=?, review_due_at=?, "
                "review_last_at=?, review_count=review_count+1, "
                f"{lapse_sql}, review_last_result=?, state_updated_at=?, updated_at=? "
                "WHERE id=?",
                (next_idx, _review_due(ts, next_idx), ts, result, ts, ts, item_id))
            self.conn.commit()
            return self._get_locked(item_id)

    def review_queue(self, now: str | None = None, due_only: bool = True,
                     limit: int = 50) -> list[dict]:
        """SRS 队列：默认只返回到期项，按到期时间升序。"""
        now_dt = _parse_ts(now)
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM items WHERE completed=1 AND review_due_at<>'' "
                "ORDER BY review_due_at, title").fetchall()
        out = []
        for row in rows:
            data = self._row_to_dict(row)
            due = _parse_ts(data["review_due_at"])
            is_due = due <= now_dt
            if due_only and not is_due:
                continue
            idx = data["review_interval_idx"]
            data["review_due"] = is_due
            data["review_interval_days"] = REVIEW_INTERVAL_DAYS[
                max(0, min(len(REVIEW_INTERVAL_DAYS) - 1, idx))]
            out.append(data)
            if len(out) >= max(1, int(limit)):
                break
        return out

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
                    "self_ratings": {}, "onboarded": False, "updated_at": ""}
        return {"role": row["role"] or "",
                "my_skills": _loads(row["my_skills_json"], []),
                "target_certs": _loads(row["target_certs_json"], []),
                "self_ratings": _loads(row["self_ratings_json"], {}),
                "onboarded": bool(row["onboarded"]),
                "updated_at": row["updated_at"] or ""}

    def set_profile(self, role=None, my_skills=None, target_certs=None,
                    onboarded: bool | None = None, self_ratings=None) -> dict:
        current = self.get_profile()
        def _clean(values):
            if values is None:
                return None
            if isinstance(values, str):
                values = [v.strip() for v in values.split(",")]
            return [str(v).strip() for v in values if str(v).strip()]
        def _clean_ratings(values):
            if not isinstance(values, dict):
                return {}
            aliases = {"none": "不会", "basic": "了解", "proficient": "熟练",
                       "不会": "不会", "了解": "了解", "熟练": "熟练"}
            out = {}
            for skill, rating in values.items():
                rating = aliases.get(str(rating).strip().lower(), aliases.get(str(rating).strip()))
                if rating and str(skill).strip():
                    out[str(skill).strip()[:60]] = rating
            return out
        profile = {
            "role": current["role"] if role is None else str(role or "").strip(),
            "my_skills": current["my_skills"] if my_skills is None else _clean(my_skills),
            "target_certs": (current["target_certs"] if target_certs is None
                             else _clean(target_certs)),
            "self_ratings": (current["self_ratings"] if self_ratings is None
                             else _clean_ratings(self_ratings)),
            "onboarded": current["onboarded"] if onboarded is None else bool(onboarded),
        }
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO user_profile (id, role, my_skills_json, target_certs_json, "
                "self_ratings_json, onboarded, updated_at) VALUES (1,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET role=excluded.role, "
                "my_skills_json=excluded.my_skills_json, "
                "target_certs_json=excluded.target_certs_json, "
                "self_ratings_json=excluded.self_ratings_json, "
                "onboarded=excluded.onboarded, updated_at=excluded.updated_at",
                (profile["role"], json.dumps(profile["my_skills"], ensure_ascii=False),
                 json.dumps(profile["target_certs"], ensure_ascii=False),
                 json.dumps(profile["self_ratings"], ensure_ascii=False),
                 int(profile["onboarded"]), now))
            self.conn.commit()
        return {**profile, "updated_at": now}

    def set_self_rating(self, skill: str, rating: str | None) -> dict:
        ratings = dict(self.get_profile().get("self_ratings") or {})
        skill = str(skill or "").strip()
        if not skill:
            raise ValueError("技能名不能为空")
        if rating is None or str(rating).strip() in ("", "clear", "清除"):
            ratings.pop(skill, None)
        else:
            aliases = {"none": "不会", "basic": "了解", "proficient": "熟练"}
            value = aliases.get(str(rating).strip().lower(), str(rating).strip())
            if value not in ("不会", "了解", "熟练"):
                raise ValueError("自评必须是 不会/了解/熟练")
            ratings[skill] = value
        return self.set_profile(self_ratings=ratings)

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
                             onboarded=profile.get("onboarded"),
                             self_ratings=(profile.get("self_ratings")
                                           if "self_ratings" in profile else None))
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
            review = entry.get("review") if isinstance(entry.get("review"), dict) else {}
            if review:
                with self._lock:
                    self.conn.execute(
                        "UPDATE items SET review_interval_idx=?, review_due_at=?, "
                        "review_last_at=?, review_count=?, review_lapses=?, "
                        "review_last_result=? WHERE id=?",
                        (max(0, min(4, int(review.get("interval_idx") or 0))),
                         str(review.get("due_at") or ""), str(review.get("last_at") or ""),
                         max(0, int(review.get("count") or 0)),
                         max(0, int(review.get("lapses") or 0)),
                         str(review.get("last_result") or "")[:20], item_id))
                    self.conn.commit()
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

    # ---------- 每日简报（数据库存储，网站调只读接口读） ----------
    @staticmethod
    def _check_brief_date(date: str) -> str:
        text = str(date or "").strip()
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"简报日期必须是 YYYY-MM-DD，收到：{date!r}")
        if parsed.strftime("%Y-%m-%d") != text:
            raise ValueError(f"简报日期必须是 YYYY-MM-DD，收到：{date!r}")
        return text

    def save_brief(self, date: str, markdown: str, title: str = "",
                   top: list | None = None, job_radar: list | None = None,
                   generated_at: str = "", source: str = "") -> dict:
        """保存某天的简报（同日覆盖）。date 为 Asia/Shanghai 日期 YYYY-MM-DD。"""
        date = self._check_brief_date(date)
        markdown = str(markdown or "")
        title = str(title or "").strip()
        if not title:
            first = next((ln.strip().lstrip("# ").strip()
                          for ln in markdown.splitlines() if ln.strip()), "")
            title = first or f"每日学习简报 · {date}"
        now = _now()
        with self._lock:
            self.conn.execute(
                "INSERT INTO briefs (date, generated_at, title, top_json, "
                "job_radar_json, markdown, source, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET "
                "generated_at=excluded.generated_at, title=excluded.title, "
                "top_json=excluded.top_json, job_radar_json=excluded.job_radar_json, "
                "markdown=excluded.markdown, source=excluded.source, "
                "updated_at=excluded.updated_at",
                (date, str(generated_at or ""), title[:300],
                 json.dumps(top or [], ensure_ascii=False),
                 json.dumps(job_radar or [], ensure_ascii=False),
                 markdown, str(source or "")[:80], now, now))
            self.conn.commit()
        return self.get_brief(date) or {}

    def _brief_row(self, row: sqlite3.Row, full: bool) -> dict:
        data = {"date": row["date"], "generated_at": row["generated_at"] or "",
                "title": row["title"] or "",
                "top": _loads(row["top_json"], []),
                "job_radar": _loads(row["job_radar_json"], []),
                "source": row["source"] or ""}
        if full:
            data["markdown"] = row["markdown"] or ""
        else:
            data["top_count"] = len(data.pop("top"))
            data["job_radar_count"] = len(data.pop("job_radar"))
        return data

    def get_brief(self, date: str) -> dict | None:
        """取某天简报全文；不存在返回 None（调用方返回友好空状态）。"""
        try:
            date = self._check_brief_date(date)
        except ValueError:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM briefs WHERE date=?", (date,)).fetchone()
        return self._brief_row(row, full=True) if row else None

    def list_briefs(self, limit: int = 30) -> list[dict]:
        """最近简报列表（不含 Markdown 全文），按日期倒序。"""
        limit = max(1, min(365, int(limit)))
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM briefs ORDER BY date DESC LIMIT ?",
                (limit,)).fetchall()
        return [self._brief_row(r, full=False) for r in rows]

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

    def record_source_run(self, source: str, ok: bool, count: int = 0,
                          latency_ms: float = 0, error: str = "",
                          day: str | None = None) -> None:
        """按天聚合来源运行：尝试/成功累加，条数取最近一轮，延迟取加权平均。"""
        from datetime import date
        day = day or date.today().isoformat()
        now = _now()
        self.record_source_health(source, ok, count, error)
        with self._lock:
            row = self.conn.execute(
                "SELECT attempts, latency_ms FROM source_health_history "
                "WHERE day=? AND source=?", (day, source)).fetchone()
            attempts = int(row["attempts"] or 0) if row else 0
            old_latency = float(row["latency_ms"] or 0) if row else 0.0
            new_latency = ((old_latency * attempts + float(latency_ms or 0))
                           / (attempts + 1)) if attempts else float(latency_ms or 0)
            self.conn.execute(
                "INSERT INTO source_health_history (day, source, attempts, successes, "
                "items, latency_ms, error, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(day, source) DO UPDATE SET attempts=attempts+1, "
                "successes=successes+excluded.successes, items=excluded.items, "
                "latency_ms=excluded.latency_ms, error=excluded.error, "
                "updated_at=excluded.updated_at",
                (day, source, 1, int(bool(ok)), int(count), new_latency,
                 "" if ok else str(error)[:500], now))
            self.conn.commit()

    def source_health_history(self, days: int = 14) -> dict[str, list[dict]]:
        from datetime import date, timedelta
        days = max(1, int(days))
        end = date.today()
        window = [(end - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM source_health_history WHERE day>=? ORDER BY day",
                (window[0],)).fetchall()
        by_source: dict[str, dict[str, dict]] = {}
        for row in rows:
            by_source.setdefault(row["source"], {})[row["day"]] = {
                "day": row["day"], "attempts": int(row["attempts"] or 0),
                "successes": int(row["successes"] or 0),
                "items": int(row["items"] or 0),
                "latency_ms": round(float(row["latency_ms"] or 0), 1),
                "success": int(row["successes"] or 0) > 0,
                "error": row["error"] or "",
            }
        return {source: [days_map.get(day, {"day": day, "attempts": 0,
                                             "successes": 0, "items": 0,
                                             "latency_ms": 0, "success": None,
                                             "error": ""})
                         for day in window]
                for source, days_map in by_source.items()}

    def source_health(self) -> list[dict]:
        history = self.source_health_history(days=14)
        with self._lock:
            rows = {r["source"]: dict(r) for r in self.conn.execute(
                "SELECT * FROM source_health")}
            counts = {r["source"]: r["c"] for r in self.conn.execute(
                "SELECT source, COUNT(*) c FROM items GROUP BY source")}
            latest = {r["source"]: r["m"] for r in self.conn.execute(
                "SELECT source, MAX(published_at) m FROM items GROUP BY source")}
        out = []
        for source in sorted(set(rows) | set(counts) | set(history)):
            row = rows.get(source, {})
            hist = history.get(source, [])
            recent = [h for h in hist[-7:] if h["attempts"]]
            attempts = sum(h["attempts"] for h in recent)
            successes = sum(h["successes"] for h in recent)
            streak = 0
            for h in reversed(hist):
                if not h["attempts"]:
                    continue
                if h["successes"] == 0:
                    streak += 1
                else:
                    break
            out.append({"source": source, "items": counts.get(source, 0),
                        "last_ok_at": row.get("last_ok_at", ""),
                        "last_error": row.get("last_error", ""),
                        "last_count": row.get("last_count", 0),
                        "latest_published_at": latest.get(source, "") or "",
                        "healthy": not row.get("last_error"),
                        "history": hist,
                        "success_rate_7d": (round(successes / attempts, 3)
                                            if attempts else None),
                        "attempts_7d": attempts,
                        "failure_streak_days": streak,
                        "last_latency_ms": (hist[-1]["latency_ms"] if hist else 0)})
        return out

    def record_job_signals(self, day: str, counts, total: int,
                           region: str = "overseas") -> None:
        from .skills import normalize_region
        region = normalize_region(region)
        if region == "all":
            region = "overseas"
        with self._lock:
            for skill, mentions in dict(counts).items():
                self.conn.execute(
                    "INSERT INTO job_signals (day, skill, region, mentions, total) "
                    "VALUES (?,?,?,?,?) ON CONFLICT(day, skill, region) DO UPDATE SET "
                    "mentions=excluded.mentions, total=excluded.total",
                    (day, skill, region, int(mentions), int(total)))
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

    # ---------- 全文 / 摘要回填（v1.6） ----------
    def save_full_text(self, item_id: str, result: dict) -> bool:
        """保存全文提取结果（成功或失败都落库，失败带原因不假装抓过）。"""
        with self._lock:
            if not self._get_locked(item_id):
                return False
            self.conn.execute(
                "INSERT INTO item_texts (item_id, status, text, blocks_json, title, "
                "chars, reason, fetched_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(item_id) DO UPDATE SET status=excluded.status, "
                "text=excluded.text, blocks_json=excluded.blocks_json, "
                "title=excluded.title, chars=excluded.chars, reason=excluded.reason, "
                "fetched_at=excluded.fetched_at",
                (item_id, str(result.get("status") or "failed")[:40],
                 str(result.get("text") or "")[:400000],
                 json.dumps(result.get("blocks") or [], ensure_ascii=False),
                 str(result.get("title") or "")[:500],
                 int(result.get("chars") or len(str(result.get("text") or ""))),
                 str(result.get("reason") or "")[:200],
                 str(result.get("fetched_at") or _now())))
            self.conn.commit()
            return True

    def get_full_text(self, item_id: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM item_texts WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["blocks"] = _loads(data.pop("blocks_json"), [])
        data["paragraphs"] = sum(
            1 for b in data["blocks"]
            if isinstance(b, dict) and b.get("type") in ("paragraph", "list_item", "quote"))
        return data

    def full_text_status_map(self) -> dict[str, dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT item_id, status, chars, fetched_at, reason FROM item_texts").fetchall()
        return {r["item_id"]: {"status": r["status"], "chars": r["chars"],
                                "fetched_at": r["fetched_at"], "reason": r["reason"]}
                for r in rows}

    def items_missing_text(self, limit: int = 50) -> list[LearningItem]:
        """还没有成功全文的文章型条目（news/paper/project/tool/video）。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT items.* FROM items LEFT JOIN item_texts "
                "ON item_texts.item_id=items.id "
                "WHERE items.item_type IN ('news','paper','project','tool','video') "
                "AND items.url<>'' AND (item_texts.item_id IS NULL "
                "OR item_texts.status<>'ok') ORDER BY items.heat DESC LIMIT ?",
                (max(1, int(limit)),)).fetchall()
        return [self._row_to_item(r) for r in rows]

    def items_missing_summary(self, limit: int = 150) -> list[LearningItem]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM items WHERE (summary='' OR summary IS NULL) "
                "AND url<>'' ORDER BY heat DESC LIMIT ?",
                (max(1, int(limit)),)).fetchall()
        return [self._row_to_item(r) for r in rows]

    def update_summary(self, item_id: str, summary: str,
                       fetch_record: dict | None = None) -> bool:
        """写回回填摘要 + summary_fetch 记录（成功填摘要，失败只记原因）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT extra_json FROM items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return False
            extra = _loads(row["extra_json"], {})
            if fetch_record:
                extra["summary_fetch"] = fetch_record
            self.conn.execute(
                "UPDATE items SET summary=CASE WHEN ?<>'' THEN ? ELSE summary END, "
                "extra_json=?, updated_at=? WHERE id=?",
                (summary or "", summary or "",
                 json.dumps(extra, ensure_ascii=False), _now(), item_id))
            self.conn.commit()
            return True

    def backfill_job_signals(self) -> int:
        """按岗位发布日期回填 job_signals 历史（只用已存岗位条目，不补造）。

        返回回填的（天×技能）行数。无日期的岗位跳过。
        """
        from .skills import extract_job_skills, region_of
        buckets: dict[tuple[str, str], dict] = {}
        with self._lock:
            rows = self.conn.execute(
                "SELECT title, summary, published_at, job_skills_json, platform, "
                "extra_json, source, item_type FROM items WHERE item_type='job'").fetchall()
        for row in rows:
            day = str(row["published_at"] or "")[:10]
            if len(day) != 10:
                continue
            skills = _loads(row["job_skills_json"], []) or \
                extract_job_skills(f"{row['title']} {row['summary']}")
            region = region_of({"extra": _loads(row["extra_json"], {}),
                                "platform": row["platform"], "source": row["source"],
                                "item_type": row["item_type"]}) or "overseas"
            bucket = buckets.setdefault((day, region), {"counts": Counter(), "total": 0})
            bucket["counts"].update(set(skills))
            bucket["total"] += 1
        written = 0
        for (day, region), bucket in buckets.items():
            self.record_job_signals(day, bucket["counts"], bucket["total"], region=region)
            written += len(bucket["counts"])
        return written

    def job_radar_trend(self, days: int = 14, top_n: int = 12,
                        region: str = "all") -> dict:
        """job_signals 历史表 → 14 天趋势 {days, skills, delta7}（缺失日为 0）。"""
        from datetime import date, timedelta
        from .skills import normalize_region
        region = normalize_region(region)
        days = max(1, int(days))
        end = date.today()
        window = [end - timedelta(days=days - 1 - i) for i in range(days)]
        index = {d.isoformat(): i for i, d in enumerate(window)}
        series: dict[str, list[int]] = {}
        sql = "SELECT day, skill, mentions FROM job_signals WHERE day>=?"
        params: list = [window[0].isoformat()]
        if region != "all":
            sql += " AND region=?"
            params.append(region)
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        for row in rows:
            pos = index.get(row["day"])
            if pos is None:
                continue
            series.setdefault(row["skill"], [0] * days)[pos] += int(row["mentions"] or 0)
        top = sorted(series, key=lambda s: -sum(series[s]))[:max(1, int(top_n))]
        half = days // 2
        return {"days": [d.isoformat() for d in window],
                "skills": {s: series[s] for s in top},
                "delta7": {s: sum(series[s][half:]) - sum(series[s][:half]) for s in top}}

    def job_radar(self, days: int = 30, top_n: int = 12,
                  region: str = "all") -> list[dict]:
        """近 N 天岗位技能雷达；无历史表数据时回退到当前岗位条目现算。

        total 按（天×地区）去重后求和：同一天的每个技能行都重复存了当天总数，
        不能直接 SUM(total)（会按技能数翻倍），也不能只取 MAX（地区合并会少算）。
        """
        from datetime import date, timedelta
        from .skills import job_radar as _radar, normalize_region
        region = normalize_region(region)
        since = (date.today() - timedelta(days=max(1, int(days)))).isoformat()
        sql = ("SELECT skill, SUM(mentions) m FROM job_signals WHERE day>=?")
        params: list = [since]
        if region != "all":
            sql += " AND region=?"
            params.append(region)
        sql += " GROUP BY skill ORDER BY m DESC LIMIT ?"
        params.append(max(1, int(top_n)))
        total_sql = ("SELECT COALESCE(SUM(t),0) total FROM ("
                     "SELECT MAX(total) t FROM job_signals WHERE day>=?")
        total_params: list = [since]
        if region != "all":
            total_sql += " AND region=?"
            total_params.append(region)
        total_sql += " GROUP BY day, region)"
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
            total = int(self.conn.execute(total_sql, total_params).fetchone()["total"] or 0)
        if rows and total:
            return [{"skill": r["skill"], "mentions": r["m"],
                     "share": round(r["m"] / total, 3), "region": region} for r in rows]
        return _radar(self.all_learning_items(limit=1000), top_n=top_n, region=region)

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
