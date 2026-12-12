"""统一 CLI：collect / brief / add / import / list / search / path / export / serve。

示例：
  python3 -m learn_signal_hub.cli collect --sample
  python3 -m learn_signal_hub.cli brief --sample
  python3 -m learn_signal_hub.cli add https://example.com/a --title "好文章" --tags AI,Python
  python3 -m learn_signal_hub.cli search Agent --tag AI
  python3 -m learn_signal_hub.cli serve --port 8000
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .collectors import SOURCE_NAMES, collect_all
from .collectors.favorites import add_favorite, import_favorites
from .config import interest_weights, load_config
from .models import LearningItem
from .pipeline.daily_brief import load_sample_items, render_brief
from .pipeline.learning import learning_path, render_path_markdown
from .pipeline.scoring import rank_items
from .storage import DEFAULT_DB, LearningStore

ROOT = Path(__file__).resolve().parents[1]


def _store(args, config) -> LearningStore:
    db = getattr(args, "db", None) or config.get("database") or str(DEFAULT_DB)
    path = Path(db)
    if not path.is_absolute():
        path = ROOT / path
    return LearningStore(path)


def _items_for(args, config, store: LearningStore) -> list[LearningItem]:
    if getattr(args, "sample", False):
        return load_sample_items()
    items = store.all_learning_items()
    return items or load_sample_items()


def _print_items(rows: list[dict]) -> None:
    if not rows:
        print("（暂无条目，先运行 collect --sample 采集样例）")
        return
    for row in rows:
        flags = ("⭐" if row.get("favorite") else "") + ("✓" if row.get("read") else "")
        print(f"[{row['id']}] {flags}{row['title']}")
        print(f"    {row['source']} · {'、'.join(row.get('tags') or []) or '未分类'}"
              f" · 热度 {row.get('heat', 0):g} · {row['url']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="learning-router",
                                     description="LearningRouter 个人学习聚合平台")
    parser.add_argument("--config", help="配置文件路径（默认 ./config.json 或内置默认）")
    parser.add_argument("--db", help="SQLite 数据库路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="采集信息源并入库")
    c.add_argument("--sample", action="store_true", help="离线样例，不联网")
    c.add_argument("--source", action="append", choices=SOURCE_NAMES,
                   help="只采指定源，可重复；默认全部启用的源")
    c.add_argument("--no-store", action="store_true", help="只打印，不入库")

    b = sub.add_parser("brief", help="生成每日学习简报")
    b.add_argument("--sample", action="store_true")
    b.add_argument("--output", help="写到文件")
    b.add_argument("--top-n", type=int, default=None,
                   help="简报条数（默认读配置 brief.top_n，再默认 10）")

    a = sub.add_parser("add", help="手动添加收藏链接")
    a.add_argument("url"); a.add_argument("--title", default="")
    a.add_argument("--summary", default=""); a.add_argument("--tags", default="")
    a.add_argument("--note", default="")

    imp = sub.add_parser("import", help="导入收藏（JSON/CSV/每行一个 URL）")
    imp.add_argument("source")

    li = sub.add_parser("list", help="列出条目")
    li.add_argument("--tag", default=""); li.add_argument("--source", default="")
    li.add_argument("--favorite", action="store_true")
    li.add_argument("--limit", type=int, default=50)
    li.add_argument("--json", action="store_true")

    se = sub.add_parser("search", help="搜索条目")
    se.add_argument("query"); se.add_argument("--tag", default="")
    se.add_argument("--limit", type=int, default=50)
    se.add_argument("--json", action="store_true")

    pa = sub.add_parser("path", help="生成学习路径")
    pa.add_argument("--topic", default=""); pa.add_argument("--sample", action="store_true")
    pa.add_argument("--output", help="写到文件")

    ex = sub.add_parser("export", help="导出条目为 Markdown 或 JSON")
    ex.add_argument("--format", choices=["md", "json"], default="md")
    ex.add_argument("--sample", action="store_true")
    ex.add_argument("--output", help="写到文件")

    sv = sub.add_parser("serve", help="启动本地 Web 服务（仪表盘 + API）")
    sv.add_argument("--host", default="127.0.0.1"); sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--no-seed", action="store_true", help="数据库为空时不灌入样例")

    bs = sub.add_parser("build-site", help="生成 GitHub Pages 公网静态站点（docs/）")
    bs.add_argument("--sample", action="store_true", help="离线样例，不联网")
    bs.add_argument("--from-db", action="store_true",
                    help="用本地数据库的公开条目生成（排除个人收藏）")
    bs.add_argument("--out", help="输出目录（默认 docs/）")

    args = parser.parse_args(argv)
    config = load_config(args.config)
    weights = interest_weights(config)

    if args.cmd == "serve":
        from .web.server import serve
        db = Path(args.db or config.get("database") or DEFAULT_DB)
        if not db.is_absolute():
            db = ROOT / db
        return serve(args.host, args.port, db, config, seed_sample=not args.no_seed)

    store = _store(args, config)
    try:
        if args.cmd == "collect":
            items, errors = collect_all(config, sources=args.source, sample=args.sample)
            for source, err in errors.items():
                print(f"# {source} 采集失败，已降级样例：{err}")
            if args.no_store:
                print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
            else:
                result = store.upsert_items(items)
                print(f"采集 {len(items)} 条：新增 {result['inserted']}，"
                      f"去重更新 {result['updated']}，库中共 {store.count()} 条。")
            return 0
        if args.cmd == "brief":
            items = _items_for(args, config, store)
            top_n = args.top_n
            if top_n is None:
                try:
                    top_n = int((config.get("brief") or {}).get("top_n", 10))
                except (TypeError, ValueError):
                    top_n = 10
            brief = render_brief(items, weights, top_n=max(0, top_n),
                                 personal_weights=store.personal_tag_weights())
            if args.output:
                out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(brief, encoding="utf-8"); print(f"已写入 {args.output}")
            else:
                print(brief)
            return 0
        if args.cmd == "add":
            tags = [t.strip() for t in args.tags.split(",") if t.strip()]
            fav_file = ROOT / ((config.get("sources") or {}).get("favorites") or {}).get(
                "file", "data/favorites.json")
            try:
                item = add_favorite(args.url, args.title, args.summary, tags, args.note, path=fav_file)
            except ValueError as exc:
                print(f"添加失败：{exc}")
                return 2
            store.upsert_item(item); store.set_favorite(item.id, True)
            print(f"已收藏：{item.title}（{item.id}）")
            return 0
        if args.cmd == "import":
            fav_file = ROOT / ((config.get("sources") or {}).get("favorites") or {}).get(
                "file", "data/favorites.json")
            try:
                count = import_favorites(args.source, path=fav_file)
            except (OSError, ValueError) as exc:
                print(f"导入失败：{exc}")
                return 2
            from .collectors.favorites import list_favorites
            store.upsert_items(list_favorites(fav_file))
            print(f"已导入 {count} 条收藏，库中共 {store.count()} 条。")
            return 0
        if args.cmd in ("list", "search"):
            rows = store.list_items(
                search=getattr(args, "query", ""), tag=args.tag,
                source=getattr(args, "source", ""),
                favorite=True if getattr(args, "favorite", False) else None,
                limit=max(1, args.limit))
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                _print_items(rows)
            return 0
        if args.cmd == "path":
            items = _items_for(args, config, store)
            text = render_path_markdown(
                learning_path(items, topic=args.topic, interests=list(weights)), args.topic)
            if args.output:
                out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8"); print(f"已写入 {args.output}")
            else:
                print(text)
            return 0
        if args.cmd == "export":
            items = _items_for(args, config, store)
            if args.format == "json":
                text = json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2)
            else:
                ranked = rank_items(items, weights,
                                    personal_weights=store.personal_tag_weights())
                lines = ["# LearningRouter 导出", ""]
                for item, score in ranked:
                    lines += [f"## [{item.title}]({item.url})",
                              f"- 来源：{item.source} · 标签：{'、'.join(item.tags)} · 分数：{score}",
                              f"- {item.summary}", ""]
                text = "\n".join(lines)
            if args.output:
                out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8"); print(f"已写入 {args.output}")
            else:
                print(text)
            return 0
        if args.cmd == "build-site":
            from .site import DEFAULT_OUT, build_site
            result = build_site(config, sample=args.sample,
                                store=store if args.from_db else None,
                                interests=weights,
                                out_dir=Path(args.out) if args.out else DEFAULT_OUT)
            print(f"公网站点已生成：{result['total']} 条（{result['data_source']}）")
            print(f"  {result['files']['index']}")
            print(f"  {result['files']['data']}")
            print("推送到 GitHub 后，GitHub Pages（main 分支 /docs）即可公网打开："
                  "https://xiyangsuna.github.io/LearningRouter/")
            return 0
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
