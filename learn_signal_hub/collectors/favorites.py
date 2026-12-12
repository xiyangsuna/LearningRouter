"""个人收藏采集器：手动添加链接、列出收藏、从 JSON/CSV/纯文本导入。

收藏文件是 JSON 数组，每条至少有 url，可选 title/summary/tags/note。
默认路径 data/favorites.json（已被 .gitignore 忽略，不会误提交个人数据）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path

from ..models import LearningItem, is_safe_http_url, normalize_url
from ..portability import parse_bookmarks_html
from .rss_aggregator import tag_item

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILE = ROOT / "data" / "favorites.json"


def _load_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else (
        data.get("items", []) if isinstance(data, dict) else [])
    return [r for r in rows if isinstance(r, dict)]


def row_to_item(row: dict) -> LearningItem:
    tags = row.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    elif not isinstance(tags, list):
        tags = []
    item = LearningItem(
        title=row.get("title") or row.get("url", ""), url=row.get("url", ""),
        source="favorites", source_type=row.get("source_type", "article"),
        summary=row.get("summary") or row.get("note", ""), tags=list(tags),
        published_at=row.get("added_at", ""), heat=100.0,
        extra={"note": row.get("note", ""), "favorite": True})
    return tag_item(item)


def list_favorites(path: str | Path = DEFAULT_FILE) -> list[LearningItem]:
    return [row_to_item(r) for r in _load_rows(Path(path)) if r.get("url")]


def _write_rows(path: Path, rows: list[dict]) -> None:
    """原子写收藏文件：先写临时文件再替换，崩溃不会写坏原文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _merge_row(rows: list[dict], row: dict) -> list[dict]:
    """同 URL（规范化后）覆盖旧行，避免 utm 参数不同就存两份。"""
    key = normalize_url(row["url"])
    return [r for r in rows if normalize_url(r.get("url", "")) != key] + [row]


def add_favorite(url: str, title: str = "", summary: str = "",
                 tags: list[str] | None = None, note: str = "",
                 path: str | Path = DEFAULT_FILE) -> LearningItem:
    if not is_safe_http_url(url):
        raise ValueError(f"收藏链接必须是 http/https 地址：{url!r}")
    path = Path(path)
    row = {"url": url, "title": title or url, "summary": summary,
           "tags": tags or [], "note": note,
           "added_at": datetime.now(timezone.utc).isoformat()}
    _write_rows(path, _merge_row(_load_rows(path), row))
    return row_to_item(row)


def parse_import_text(text: str, filename: str = "") -> list[dict]:
    """解析导入内容：JSON 数组 / CSV(url,title,summary,tags) / 每行一个 URL。"""
    text = text.strip()
    if not text:
        return []
    if filename.lower().endswith((".html", ".htm")) or "NETSCAPE-Bookmark" in text:
        return parse_bookmarks_html(text)
    if text.startswith("[") or text.startswith("{"):
        data = json.loads(text)
        rows = data if isinstance(data, list) else data.get("items", [])
        return [r for r in rows if isinstance(r, dict) and r.get("url")]
    if filename.endswith(".csv") or ",title" in text.splitlines()[0].lower():
        return [dict(r) for r in csv.DictReader(io.StringIO(text)) if r.get("url")]
    return [{"url": line.strip()} for line in text.splitlines()
            if line.strip().startswith(("http://", "https://"))]


def import_favorites(source: str | Path, path: str | Path = DEFAULT_FILE) -> int:
    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(
            f"导入文件不存在：{source}。支持 JSON/CSV/每行一个 URL/浏览器书签 HTML，"
            "例如 sample_data/sample_favorites.json")
    try:
        rows = parse_import_text(source.read_text(encoding="utf-8"), source.name)
    except json.JSONDecodeError as exc:
        raise ValueError(f"导入文件不是合法 JSON：{source}（第 {exc.lineno} 行：{exc.msg}）") from exc
    valid = [r for r in rows if is_safe_http_url(r.get("url", ""))]
    merged = _load_rows(Path(path))
    for row in valid:  # 批量导入只读写一次文件，不逐条重写
        tags = row.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        elif not isinstance(tags, list):
            tags = []
        merged = _merge_row(merged, {
            "url": row["url"], "title": row.get("title") or row["url"],
            "summary": row.get("summary", ""), "tags": tags,
            "note": row.get("note", ""),
            "added_at": datetime.now(timezone.utc).isoformat()})
    if valid:
        _write_rows(Path(path), merged)
    return len(valid)


def sample_items() -> list[LearningItem]:
    sample = ROOT / "sample_data" / "sample_favorites.json"
    if sample.exists():
        return [row_to_item(r) for r in _load_rows(sample)]
    return []


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="个人收藏：add / list / import")
    p.add_argument("--file", default=str(DEFAULT_FILE), help="收藏文件路径")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("add"); a.add_argument("url"); a.add_argument("--title", default="")
    a.add_argument("--summary", default=""); a.add_argument("--tags", default="")
    a.add_argument("--note", default="")
    sub.add_parser("list")
    imp = sub.add_parser("import"); imp.add_argument("source")
    sub.add_parser("sample")
    args = p.parse_args(argv)
    if args.cmd == "add":
        item = add_favorite(args.url, args.title, args.summary,
                            [t.strip() for t in args.tags.split(",") if t.strip()],
                            args.note, path=args.file)
        print(json.dumps(item.to_dict(), ensure_ascii=False, indent=2))
    elif args.cmd == "import":
        print(f"已导入 {import_favorites(args.source, path=args.file)} 条收藏到 {args.file}")
    elif args.cmd == "sample":
        print(json.dumps([i.to_dict() for i in sample_items()], ensure_ascii=False, indent=2))
    else:
        print(json.dumps([i.to_dict() for i in list_favorites(args.file)],
                         ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
