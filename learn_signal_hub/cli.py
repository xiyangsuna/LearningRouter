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
import os
import sys
from pathlib import Path

from .collectors import SOURCE_NAMES, collect_all
from .collectors.favorites import add_favorite, import_favorites
from .config import interest_weights, load_config
from .models import LearningItem, normalize_url
from .portability import parse_opml, render_bookmarks_html, render_csv, render_opml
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


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"必须是大于等于 1 的整数，收到 {value}")
    return number


def _doctor(args, config) -> int:
    """自检：环境/配置/数据库/样例/公网数据/可选密钥，一眼看出哪一步没就绪。"""
    checks: list[tuple[str, bool, str]] = []
    checks.append(("Python 版本", sys.version_info >= (3, 10),
                   f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}（需要 >= 3.10）"))
    feeds = ((config.get("sources") or {}).get("rss") or {}).get("feeds") or []
    checks.append(("RSS 订阅", True,
                   f"{len(feeds)} 个" + ("" if feeds else "（为空：collect 时 RSS 源无内容，可用 import-opml 导入订阅）")))
    enabled = [s for s in SOURCE_NAMES
               if ((config.get("sources") or {}).get(s, {}) or {}).get("enabled", True)]
    checks.append(("信息源通道", True, f"{len(enabled)}/{len(SOURCE_NAMES)} 个启用：{'、'.join(enabled)}"))
    db = Path(args.db or config.get("database") or DEFAULT_DB)
    if not db.is_absolute():
        db = ROOT / db
    if db.exists():
        try:
            store = LearningStore(db); count = store.count()
            health = store.source_health()
            store.close()
            checks.append(("数据库", True, f"{db}，共 {count} 条"))
            for row in health:
                checks.append((f"来源 {row['source']}", row["healthy"],
                               f"库中 {row['items']} 条"
                               + (f"，最近成功 {row['last_ok_at']}" if row["last_ok_at"] else "")
                               + (f"，最近失败：{row['last_error'][:80]}" if row["last_error"] else "")))
        except Exception as exc:  # 数据库损坏也要人话报告，不抛 traceback
            checks.append(("数据库", False, f"{db} 打不开：{exc}。可先备份后删除该文件，collect 会重建"))
    else:
        checks.append(("数据库", True, f"{db} 尚不存在（首次 collect/demo 时自动创建）"))
    sample_dir = ROOT / "sample_data"
    samples = sorted(sample_dir.glob("sample_*")) if sample_dir.exists() else []
    checks.append(("离线样例", bool(samples), f"{len(samples)} 个样例文件（demo/collect --sample 用）"))
    data_json = ROOT / "docs" / "data.json"
    if data_json.exists():
        try:
            data = json.loads(data_json.read_text(encoding="utf-8"))
            total = (data.get("stats") or {}).get("total", len(data.get("items") or []))
            checks.append(("公网数据 docs/data.json", total > 0,
                           f"{total} 条，生成于 {data.get('generated_at', '未知')}"))
        except (OSError, ValueError) as exc:
            checks.append(("公网数据 docs/data.json", False, f"解析失败：{exc}，可运行 build-site 重新生成"))
    for name in ("LEARNING_ROUTER_LLM_API_KEY", "YOUTUBE_API_KEY"):
        checks.append((f"可选密钥 {name}", True,
                       "已设置" if os.environ.get(name) else "未设置（不影响运行，自动降级）"))
    if getattr(args, "json", False):
        print(json.dumps([{"check": n, "ok": ok, "detail": d} for n, ok, d in checks],
                         ensure_ascii=False, indent=2))
    else:
        for name, ok, detail in checks:
            print(f"{'✅' if ok else '❌'} {name}：{detail}")
        print("下一步：python3 -m learn_signal_hub.cli demo   # 一条命令看离线演示简报")
    return 0 if all(ok for _, ok, _ in checks) else 1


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
    b.add_argument("--top-n", type=_positive_int, default=None,
                   help="简报条数（默认读配置 brief.top_n，再默认 10）")

    a = sub.add_parser("add", help="手动添加收藏链接")
    a.add_argument("url"); a.add_argument("--title", default="")
    a.add_argument("--summary", default=""); a.add_argument("--tags", default="")
    a.add_argument("--note", default="")

    imp = sub.add_parser("import", help="导入收藏（JSON/CSV/每行一个 URL/浏览器书签 HTML）")
    imp.add_argument("source")

    li = sub.add_parser("list", help="列出条目")
    li.add_argument("--tag", default=""); li.add_argument("--source", default="")
    li.add_argument("--favorite", action="store_true")
    li.add_argument("--limit", type=_positive_int, default=50)
    li.add_argument("--json", action="store_true")

    se = sub.add_parser("search", help="搜索条目")
    se.add_argument("query"); se.add_argument("--tag", default="")
    se.add_argument("--limit", type=_positive_int, default=50)
    se.add_argument("--json", action="store_true")

    pa = sub.add_parser("path", help="生成学习路径")
    pa.add_argument("--topic", default=""); pa.add_argument("--sample", action="store_true")
    pa.add_argument("--output", help="写到文件")

    ex = sub.add_parser("export", help="导出条目为 Markdown/JSON/CSV/浏览器书签 HTML")
    ex.add_argument("--format", choices=["md", "json", "csv", "html"], default="md")
    ex.add_argument("--sample", action="store_true")
    ex.add_argument("--output", help="写到文件")

    sv = sub.add_parser("serve", help="启动本地 Web 服务（仪表盘 + API）")
    sv.add_argument("--host", default="127.0.0.1"); sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--no-seed", action="store_true", help="数据库为空时不灌入样例")

    dm = sub.add_parser("demo", help="一条命令离线演示：样例入库 + 简报（幂等，可反复跑）")
    dm.add_argument("--no-store", action="store_true", help="只看简报，不写入数据库")
    dm.add_argument("--top-n", type=_positive_int, default=5, help="演示简报条数（默认 5）")

    dc = sub.add_parser("doctor", help="自检环境/配置/数据库/样例/公网数据")
    dc.add_argument("--json", action="store_true", help="以 JSON 输出检查结果")

    rd = sub.add_parser("radar", help="岗位技能雷达（市场在要什么技能）")
    rd.add_argument("--sample", action="store_true", help="用离线样例岗位计算")
    rd.add_argument("--days", type=_positive_int, default=30, help="统计天数（默认 30）")

    io_ = sub.add_parser("import-opml", help="从 OPML 导入 RSS 订阅到 config.json（FreshRSS/Miniflux/Feedly 导出）")
    io_.add_argument("source", help="OPML 文件路径")
    io_.add_argument("--dry-run", action="store_true", help="只预览将导入哪些订阅，不写文件")

    eo = sub.add_parser("export-opml", help="把当前 RSS 订阅导出为 OPML（可迁移到其他阅读器）")
    eo.add_argument("--output", help="写到文件（默认打印到终端）")

    bs = sub.add_parser("build-site", help="生成 GitHub Pages 公网静态站点（docs/）")
    bs.add_argument("--sample", action="store_true", help="离线样例，不联网")
    bs.add_argument("--from-db", action="store_true",
                    help="用本地数据库的公开条目生成（排除个人收藏）")
    bs.add_argument("--out", help="输出目录（默认 docs/）")

    args = parser.parse_args(argv)
    if args.config and args.cmd != "import-opml" and not Path(args.config).exists():
        print(f"配置错误：指定的配置文件不存在：{args.config}。"
              "可复制 config.example.json 为 config.json 后修改，或去掉 --config 用内置默认。",
              file=sys.stderr)
        return 2
    try:
        config = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2
    weights = interest_weights(config)

    if args.cmd == "serve":
        from .web.server import serve
        db = Path(args.db or config.get("database") or DEFAULT_DB)
        if not db.is_absolute():
            db = ROOT / db
        return serve(args.host, args.port, db, config, seed_sample=not args.no_seed)

    if args.cmd == "doctor":
        return _doctor(args, config)

    store = _store(args, config)
    try:
        if args.cmd == "demo":
            items, _errors = collect_all(config, sample=True)
            if args.no_store:
                print(f"离线演示（不入库）：{len(items)} 条样例。")
            else:
                result = store.upsert_items(items)
                print(f"离线演示：样例 {len(items)} 条，新增 {result['inserted']}，"
                      f"去重更新 {result['updated']}，库中共 {store.count()} 条。")
            print(render_brief(items, weights, top_n=args.top_n,
                               personal_weights=store.personal_tag_weights()))
            print("下一步：serve --port 8000 看仪表盘；collect 联网采集；"
                  "import-opml <文件> 导入你的 RSS 订阅；doctor 自检。")
            return 0
        if args.cmd == "import-opml":
            src = Path(args.source)
            if not src.exists():
                print(f"导入失败：OPML 文件不存在：{src}。"
                      "在 FreshRSS/Miniflux/Feedly 里导出订阅为 .opml 后再试。", file=sys.stderr)
                return 2
            try:
                feeds = parse_opml(src.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                print(f"导入失败：{exc}", file=sys.stderr)
                return 2
            if not feeds:
                print("导入失败：OPML 里没有找到带 xmlUrl 的订阅。"
                      "确认这是订阅导出文件（不是书签 HTML，书签请用 import）。", file=sys.stderr)
                return 2
            target = Path(args.config) if args.config else ROOT / "config.json"
            existing: dict = {}
            if target.exists():
                try:
                    existing = json.loads(target.read_text(encoding="utf-8"))
                except ValueError as exc:
                    print(f"导入失败：现有配置 {target} 不是合法 JSON：{exc}", file=sys.stderr)
                    return 2
            rss_cfg = ((existing.get("sources") or {}).get("rss") or {})
            current = rss_cfg.get("feeds") or []
            if isinstance(current, str):
                current = [current]
            known = {normalize_url(str(f)) for f in current}
            added = [f for f in feeds if normalize_url(f["xml_url"]) not in known]
            for feed in added:
                print(f"  + {feed['title']}  {feed['xml_url']}"
                      + (f"（{feed['category']}）" if feed["category"] else ""))
            print(f"OPML 共 {len(feeds)} 个订阅，新增 {len(added)}，已存在跳过 {len(feeds) - len(added)}。")
            if args.dry_run:
                print("（--dry-run，未写入任何文件）")
                return 0
            if added:
                existing.setdefault("sources", {}).setdefault("rss", {})["feeds"] = \
                    list(current) + [f["xml_url"] for f in added]
                existing["sources"]["rss"].setdefault("enabled", True)
                tmp = target.with_suffix(target.suffix + ".tmp")
                tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(target)
                print(f"已写入 {target}，下次 collect 就会采集这些订阅。")
            return 0
        if args.cmd == "export-opml":
            feeds = ((config.get("sources") or {}).get("rss") or {}).get("feeds") or []
            if isinstance(feeds, str):
                feeds = [feeds]
            text = render_opml(list(feeds))
            if args.output:
                out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8")
                print(f"已导出 {len(feeds)} 个订阅到 {args.output}（可导入 FreshRSS/Miniflux/Feedly）")
            else:
                print(text, end="")
            return 0
        if args.cmd == "collect":
            items, errors = collect_all(config, sources=args.source, sample=args.sample)
            for source, err in errors.items():
                print(f"# {source} 采集失败，已降级样例：{err}")
            if args.no_store:
                print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
            else:
                result = store.upsert_items(items)
                # 记录来源健康 + 岗位信号聚合（doctor/雷达用）
                from collections import Counter as _Counter
                per_source = _Counter(i.source for i in items)
                wanted = args.source or [s for s in SOURCE_NAMES
                                         if ((config.get("sources") or {}).get(s, {}) or {}).get("enabled", True)]
                for source in wanted:
                    store.record_source_health(source, source not in errors,
                                               per_source.get(source, 0),
                                               errors.get(source, ""))
                from .skills import job_skill_counts as _jsc
                from datetime import date as _date
                job_items = [i for i in items if i.item_type == "job"]
                if job_items:
                    store.record_job_signals(_date.today().isoformat(),
                                             _jsc(job_items), len(job_items))
                print(f"采集 {len(items)} 条：新增 {result['inserted']}，"
                      f"去重更新 {result['updated']}，库中共 {store.count()} 条。")
            return 0
        if args.cmd == "radar":
            if args.sample:
                from .skills import job_radar as _radar
                rows = _radar(load_sample_items())
                total = sum(1 for i in load_sample_items() if i.item_type == "job")
            else:
                rows = store.job_radar(days=args.days)
                total = store.stats()["by_type"].get("job", 0)
            if not rows:
                print("暂无岗位信号：先运行 collect 采集岗位源（jobs），或 radar --sample 看样例。")
                return 0
            print(f"岗位技能雷达（近 {args.days} 天，基于 {total} 条岗位信号）：")
            for row in rows:
                bar = "█" * max(1, round(row["share"] * 20))
                print(f"  {row['skill']:<10} {bar} {row['mentions']} 次（{row['share']:.0%}）")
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
            if count == 0:
                print("没有导入任何收藏：文件里没找到 http/https 链接。"
                      "支持 JSON/CSV/每行一个 URL/浏览器书签 HTML；RSS 订阅 OPML 请用 import-opml。")
                return 2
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
            if args.format == "csv":
                text = render_csv(items)
            elif args.format == "html":
                text = render_bookmarks_html(items)
            elif args.format == "json":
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
