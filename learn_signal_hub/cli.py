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

from .collectors import SOURCE_NAMES, collect_all, collect_all_detailed
from .collectors.favorites import add_favorite, import_favorites
from .config import (interest_weights, load_config, resolve_profile,
                     my_skills as config_my_skills)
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
                rate = row.get("success_rate_7d")
                checks.append((f"来源 {row['source']}", row["healthy"],
                               f"库中 {row['items']} 条"
                               + (f"，最近成功 {row['last_ok_at']}" if row["last_ok_at"] else "")
                               + (f"，近7天成功率 {rate:.0%}" if isinstance(rate, (int, float)) else "")
                               + (f"，连续失败 {row['failure_streak_days']} 天"
                                  if row.get("failure_streak_days") else "")
                               + (f"，最近延迟 {row['last_latency_ms']:.0f}ms"
                                  if row.get("last_latency_ms") else "")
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

    sb = sub.add_parser("brief-save", help="把当天简报写入后端数据库 briefs 表")
    sb.add_argument("--sample", action="store_true", help="离线样例，不联网")
    sb.add_argument("--data-json", help="从已有站点 data.json 导入当天简报")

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
    rd.add_argument("--trend", action="store_true", help="显示 14 天趋势与 7 天涨跌")
    rd.add_argument("--gap", action="store_true", help="只看我的技能差距（config.my_skills 之外）")
    rd.add_argument("--region", choices=["all", "domestic", "overseas"], default="all",
                    help="地区：all 全部（默认）/ domestic 国内（V2EX 酷工作）/ overseas 海外")
    rd.add_argument("--json", action="store_true", help="以 JSON 输出")

    cl = sub.add_parser("check-links", help="检查课程/证书链接存活并写回数据库（顺序、限量）")
    cl.add_argument("--type", choices=["course", "cert", "all"], default="course",
                    help="检查哪类条目（默认 course）")
    cl.add_argument("--limit", type=_positive_int, default=60, help="最多检查条数（默认 60）")

    cc = sub.add_parser("cert-check", help="证书官方链接存活复核，生成 Markdown 报告")
    cc.add_argument("--output", default="docs/cert-liveness-report.md",
                    help="报告输出路径（默认 docs/cert-liveness-report.md）")

    io_ = sub.add_parser("import-opml", help="从 OPML 导入 RSS 订阅到 config.json（FreshRSS/Miniflux/Feedly 导出）")
    io_.add_argument("source", help="OPML 文件路径")
    io_.add_argument("--dry-run", action="store_true", help="只预览将导入哪些订阅，不写文件")

    eo = sub.add_parser("export-opml", help="把当前 RSS 订阅导出为 OPML（可迁移到其他阅读器）")
    eo.add_argument("--output", help="写到文件（默认打印到终端）")

    rt = sub.add_parser("route", help="完整推荐路线：从当前学习状态到目标岗位/证书的分阶段路线")
    rt.add_argument("--variant", choices=["full", "fast"], default=None,
                    help="full 完整版（默认）/ fast 快速版（只排高差距与证书技能）")
    rt.add_argument("--hours", type=float, default=None,
                    help="每周可投入小时数（默认取 config.route.hours_per_week，默认 5）")
    rt.add_argument("--explain", action="store_true", help="显示每步的推荐分量")
    rt.add_argument("--json", action="store_true", help="以 JSON 输出")
    rt.add_argument("--sample", action="store_true", help="用离线样例 + 演示画像")
    rt.add_argument("--output", help="写到文件")

    rc = sub.add_parser("recommend", help="个性化推荐：根据你的学习情况推荐下一步学什么")
    rc.add_argument("--top-n", type=_positive_int, default=6, help="推荐条数（默认 6）")
    rc.add_argument("--explain", action="store_true", help="显示每条的推荐分量与惩罚")
    rc.add_argument("--json", action="store_true", help="以 JSON 输出")
    rc.add_argument("--sample", action="store_true", help="用离线样例 + 演示画像")

    pf = sub.add_parser("profile", help="学习画像：目标岗位 / 已掌握技能 / 目标证书")
    pfsub = pf.add_subparsers(dest="profile_cmd", required=True)
    pfs = pfsub.add_parser("show", help="查看画像与技能掌握度")
    pfs.add_argument("--json", action="store_true")
    pfi = pfsub.add_parser("init", help="设置画像（不带参数时交互式询问）")
    pfi.add_argument("--role", default="", help="目标岗位，如 Agent 开发工程师")
    pfi.add_argument("--skills", default="", help="已掌握技能，逗号分隔，如 Python,Java,Prompt")
    pfi.add_argument("--target-certs", default="", help="目标证书代码，逗号分隔，如 AI-103,AIF-C01")
    pfr = pfsub.add_parser("rate", help="技能自评：不会/了解/熟练（与行为证据融合校准）")
    pfr.add_argument("skill", help="技能名，如 Agent")
    pfr.add_argument("rating", nargs="?", choices=["不会", "了解", "熟练"],
                     help="自评档位；省略并加 --clear 可清除")
    pfr.add_argument("--clear", action="store_true", help="清除该技能自评")

    rv = sub.add_parser("review", help="SRS 复习：查看到期队列或记录记得/忘了")
    rv.add_argument("tokens", nargs="*", help="mark <条目id或URL> remembered|forgot")
    rv.add_argument("--due", action="store_true", help="只看到期复习（默认）")
    rv.add_argument("--all", action="store_true", help="看全部已排期复习")
    rv.add_argument("--json", action="store_true", help="以 JSON 输出")

    ct = sub.add_parser("certs", help="证书推荐：按岗位/差距/备考可行性排序")
    ct.add_argument("--recommend", action="store_true", help="输出推荐考取 Top 3")
    ct.add_argument("--sample", action="store_true", help="用离线样例 + 演示画像")
    ct.add_argument("--json", action="store_true", help="以 JSON 输出")
    ct.add_argument("--top-n", type=_positive_int, default=3, help="推荐条数（默认 3）")

    wk = sub.add_parser("weekly", help="学习周报：本周学完/路线增量/雷达升降/下周计划")
    wk.add_argument("--sample", action="store_true", help="用离线样例 + 演示画像")
    wk.add_argument("--json", action="store_true", help="以 JSON 输出")
    wk.add_argument("--output", help="写到文件")

    st = sub.add_parser("state", help="学习状态：收藏/已读/学完/不感兴趣")
    stsub = st.add_subparsers(dest="state_cmd", required=True)
    stm = stsub.add_parser("mark", help="标记一条的状态（按 id 或 URL）")
    stm.add_argument("ref", help="条目 id 或 URL（list/search 里能看到 id）")
    stm.add_argument("state", choices=["favorite", "read", "completed", "skipped",
                                       "done", "skip"],
                     help="favorite 收藏 / read 已读 / completed 学完 / skipped 不感兴趣")
    stm.add_argument("--off", action="store_true", help="取消该状态")
    stl = stsub.add_parser("list", help="列出全部学习状态")
    stl.add_argument("--json", action="store_true")
    ste = stsub.add_parser("export", help="导出画像+状态 JSON（可导入公网页面）")
    ste.add_argument("--output", help="写到文件（默认打印）")
    sti = stsub.add_parser("import", help="导入画像+状态 JSON")
    sti.add_argument("source", help="export 导出的 JSON 文件")

    ft = sub.add_parser("fetch-text", help="全文抓取与摘要回填（本地阅读，遵守 robots）")
    ft.add_argument("--item", default="", help="只抓一条（条目 id 或 URL）")
    ft.add_argument("--all-missing", action="store_true",
                    help="抓全部还没有成功全文的文章型条目")
    ft.add_argument("--summaries", action="store_true",
                    help="回填无摘要条目（meta/首段，失败记原因）")
    ft.add_argument("--limit", type=_positive_int, default=50, help="最多抓取条数（默认 50）")
    ft.add_argument("--show", action="store_true", help="抓完打印全文（单条模式）")

    ru = sub.add_parser("rules", help="规则过滤：隐藏/置顶/打标/整源静音（rules.json）")
    rusub = ru.add_subparsers(dest="rules_cmd", required=True)
    rusub.add_parser("list", help="列出全部规则")
    rua = rusub.add_parser("add", help="新增一条规则")
    rua.add_argument("--action", required=True, choices=["hide", "pin", "tag", "mute-source"])
    rua.add_argument("--keyword", default="", help="标题/摘要关键词")
    rua.add_argument("--source", default="", help="来源名，如 reddit")
    rua.add_argument("--channel", default="", help="频道 item_type，如 video")
    rua.add_argument("--skill", default="", help="技能名，如 Agent")
    rua.add_argument("--platform", default="", help="平台名，如 V2EX")
    rua.add_argument("--tag", default="", help="tag 动作要打的标签")
    rua.add_argument("--name", default="", help="规则名（可选）")
    rur = rusub.add_parser("remove", help="按 id 删除规则")
    rur.add_argument("rule_id")
    rut = rusub.add_parser("test", help="试运行：每条规则命中数与总隐藏数")
    rut.add_argument("--sample", action="store_true", help="用离线样例试运行")
    rue = rusub.add_parser("export", help="导出规则 JSON")
    rue.add_argument("--output", help="写到文件（默认打印）")
    rui = rusub.add_parser("import", help="导入规则 JSON（覆盖现有）")
    rui.add_argument("source")

    ql = sub.add_parser("quality", help="数据质量报告：摘要/打标覆盖率、过期归档、课程覆盖")
    ql.add_argument("--sample", action="store_true", help="用离线样例计算")
    ql.add_argument("--fix", action="store_true",
                    help="修复：按新规则重打标落库 + 摘要回填（联网）")
    ql.add_argument("--json", action="store_true", help="以 JSON 输出")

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
        db = Path(args.db or os.environ.get("LEARNING_ROUTER_DB")
                  or config.get("database") or DEFAULT_DB)
        if not db.is_absolute():
            db = ROOT / db
        port = args.port
        env_port = os.environ.get("PORT")
        if env_port:  # Railway 等平台注入 $PORT 时优先
            try:
                port = int(env_port)
            except ValueError:
                pass
        return serve(args.host, port, db, config, seed_sample=not args.no_seed)

    if args.cmd == "brief-save":
        from .site import build_site_data, save_site_brief
        store = _store(args, config)
        try:
            if args.data_json:
                data = json.loads(Path(args.data_json).read_text(encoding="utf-8"))
            else:
                items = _items_for(args, config, store)
                data = build_site_data(items, interests=weights,
                                       data_source="离线样例" if args.sample else "本地数据库")
            saved = save_site_brief(store, data)
            print(f"简报已入库：{saved['date']}《{saved['title']}》"
                  f"（top {len(saved.get('top') or [])} 条）")
            return 0
        finally:
            store.close()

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
                               personal_weights=store.personal_tag_weights(),
                               profile=resolve_profile(config, store),
                               state_map=store.state_map()))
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
            items, errors, stats = collect_all_detailed(
                config, sources=args.source, sample=args.sample)
            for source, err in errors.items():
                print(f"# {source} 采集失败，已降级样例：{err}")
            if args.no_store:
                print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
            else:
                result = store.upsert_items(items)
                # 记录来源健康历史 + 岗位信号聚合（doctor/雷达用）；样例采集不污染真实历史
                wanted = args.source or [s for s in SOURCE_NAMES
                                         if ((config.get("sources") or {}).get(s, {}) or {}).get("enabled", True)]
                for source in wanted:
                    stat = stats.get(source, {})
                    if args.sample:
                        store.record_source_health(source, source not in errors,
                                                   int(stat.get("count") or 0),
                                                   errors.get(source, ""))
                    else:
                        store.record_source_run(source, bool(stat.get("ok")),
                                                int(stat.get("count") or 0),
                                                float(stat.get("latency_ms") or 0),
                                                errors.get(source, ""))
                # 岗位信号按发布日期×地区分桶回填历史，再补今日地区快照
                store.backfill_job_signals()
                from .skills import filter_jobs_by_region, job_skill_counts as _jsc
                from datetime import date as _date
                for region in ("domestic", "overseas"):
                    region_jobs = filter_jobs_by_region(items, region)
                    if region_jobs:
                        store.record_job_signals(_date.today().isoformat(),
                                                 _jsc(region_jobs), len(region_jobs),
                                                 region=region)
                print(f"采集 {len(items)} 条：新增 {result['inserted']}，"
                      f"去重更新 {result['updated']}，库中共 {store.count()} 条。")
            return 0
        if args.cmd == "radar":
            from .skills import (REGION_LABELS, enriched_radar, filter_jobs_by_region,
                                 radar_non_skill, skill_gap)
            mine = config_my_skills(config)
            region = args.region
            if args.sample:
                items = load_sample_items()
            else:
                store.backfill_job_signals()
                items = store.all_learning_items(limit=2000)
            total = len(filter_jobs_by_region(items, region))
            if args.json:
                rows = enriched_radar(items, my_skills=mine, region=region)
                if not args.sample:
                    trend = store.job_radar_trend(region=region)
                    for row in rows:
                        if row["skill"] in trend["skills"]:
                            row["trend"] = trend["skills"][row["skill"]]
                            row["delta7"] = trend["delta7"].get(row["skill"], row.get("delta7"))
                print(json.dumps({"region": region, "label": REGION_LABELS[region],
                                  "total": total, "radar": rows,
                                  "skill_gap": skill_gap(items, mine, region=region),
                                  "non_skill": radar_non_skill(items, region=region)},
                                 ensure_ascii=False, indent=2))
                return 0
            if args.gap:
                gaps = skill_gap(items, mine, region=region)
                if not mine:
                    print("尚未配置 my_skills：在 config.json 里写 \"my_skills\": [\"Python\", ...] 后再看差距。")
                    return 0
                if not gaps:
                    print("暂无差距：雷达 Top 技能都在你的 my_skills 里，或岗位信号不足。")
                    return 0
                print(f"我的技能差距（{REGION_LABELS[region]}；已掌握：{'、'.join(mine)}；基于 {total} 条岗位信号）：")
                for row in gaps:
                    bar = "█" * max(1, round(row["share"] * 20))
                    delta = row.get("delta7")
                    dnote = f"，近7天 {'▲' if (delta or 0) > 0 else '▼' if (delta or 0) < 0 else '—'}{abs(delta)}" if delta is not None else ""
                    print(f"  {row['skill']:<10} {bar} {row['mentions']} 次（{row['share']:.0%}）{dnote}")
                return 0
            rows = enriched_radar(items, my_skills=mine, region=region)
            if not args.sample:
                trend = store.job_radar_trend(region=region)
                for row in rows:
                    if row["skill"] in trend["skills"]:
                        row["trend"] = trend["skills"][row["skill"]]
                        row["delta7"] = trend["delta7"].get(row["skill"], row.get("delta7"))
            if not rows:
                print("暂无岗位信号：先运行 collect 采集岗位源（jobs），或 radar --sample 看样例。")
                return 0
            print(f"岗位技能雷达（{REGION_LABELS[region]}，近 {args.days} 天，基于 {total} 条岗位信号）：")
            for row in rows:
                bar = "█" * max(1, round(row["share"] * 20))
                gap_note = "（差距）" if row.get("gap") else ""
                region_note = ""
                if region == "all" and row.get("domestic_mentions"):
                    region_note = f"（国内 {row['domestic_mentions']} 次 {row['domestic_share']:.0%}）"
                print(f"  {row['skill']:<10} {bar} {row['mentions']} 次（{row['share']:.0%}）{gap_note}{region_note}")
                if args.trend and row.get("trend"):
                    blocks = "▁▂▃▄▅▆▇█"
                    peak = max(1, max(row["trend"]))
                    spark = "".join(blocks[min(7, round(7 * v / peak))] for v in row["trend"])
                    delta = row.get("delta7")
                    dnote = f"近7天 {'▲' if (delta or 0) > 0 else '▼' if (delta or 0) < 0 else '—'}{abs(delta)}" if delta is not None else "无历史"
                    print(f"             14天 {spark} {dnote}")
            non_skill = radar_non_skill(items, region=region)
            if non_skill:
                print("非技能要求（不进排名）：" +
                      "、".join(f"{r['skill']} {r['mentions']} 次" for r in non_skill))
            return 0
        if args.cmd == "check-links":
            from .liveness import check_urls
            types = ("course", "cert") if args.type == "all" else (args.type,)
            rows = [r for r in store.list_items(limit=1000) if r["item_type"] in types]
            rows = rows[:args.limit]
            if not rows:
                print("库里没有可检查的条目：先运行 collect 采集课程/证书。")
                return 0
            print(f"顺序检查 {len(rows)} 条链接（带延迟，礼貌请求）…")
            results = check_urls([r["url"] for r in rows], cap=args.limit)
            counts = {"alive": 0, "dead": 0, "unknown": 0}
            for row in rows:
                res = results.get(row["url"])
                if res is None:
                    continue
                store.update_item_extra(row["id"], {
                    "liveness_status": res["status"],
                    "liveness_checked_at": res["checked_at"],
                    "liveness_http_status": res["http_status"],
                    "liveness_final_url": res["final_url"],
                    "liveness_redirected": res["redirected"]})
                counts[res["status"]] += 1
                if res["status"] == "dead":
                    print(f"  失效：{row['title']}（{row['url']}，HTTP {res['http_status']}）")
            print(f"检查完成：存活 {counts['alive']}，失效 {counts['dead']}，"
                  f"未知 {counts['unknown']}。结果已写回数据库，失效课程会自动退出学习路径。")
            return 0
        if args.cmd == "cert-check":
            from .collectors.certs import cert_catalog
            from .liveness import check_urls, render_cert_liveness_report
            catalog = cert_catalog()
            print(f"顺序复核 {len(catalog)} 张证书的官方链接…")
            results = check_urls([c["official_url"] for c in catalog], cap=len(catalog))
            report = render_cert_liveness_report(catalog, results)
            out = Path(args.output)
            if not out.is_absolute():
                out = ROOT / out
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(report, encoding="utf-8")
            # 同步写回库中证书条目的存活状态（站点证书表用）
            cert_rows = {r["extra"].get("code"): r
                         for r in store.list_items(item_type="cert", limit=100)}
            for cert in catalog:
                res = results.get(cert["official_url"])
                row = cert_rows.get(cert["code"])
                if res and row:
                    store.update_item_extra(row["id"], {
                        "liveness_status": res["status"],
                        "liveness_checked_at": res["checked_at"],
                        "liveness_http_status": res["http_status"],
                        "liveness_final_url": res["final_url"],
                        "liveness_redirected": res["redirected"]})
            alive = sum(1 for r in results.values() if r["status"] == "alive")
            dead = sum(1 for r in results.values() if r["status"] == "dead")
            print(f"复核完成：存活 {alive}，失效 {dead}，未知 {len(results) - alive - dead}。")
            print(f"报告已写入 {out}")
            return 0
        if args.cmd == "brief":
            items = _items_for(args, config, store)
            top_n = args.top_n
            if top_n is None:
                try:
                    top_n = int((config.get("brief") or {}).get("top_n", 10))
                except (TypeError, ValueError):
                    top_n = 10
            from .rules import load_rules
            brief = render_brief(items, weights, top_n=max(0, top_n),
                                 personal_weights=store.personal_tag_weights(),
                                 profile=resolve_profile(config, store),
                                 state_map=store.state_map(),
                                 health=store.source_health(),
                                 rules=load_rules(config=config))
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
            from .skills import skill_gap as _gap
            items = _items_for(args, config, store)
            profile = resolve_profile(config, store)
            gaps = [g["skill"] for g in _gap(items, profile["my_skills"])]
            text = render_path_markdown(
                learning_path(items, topic=args.topic, interests=list(weights),
                              gap_skills=gaps, state_map=store.state_map()), args.topic)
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
        if args.cmd == "profile":
            from .pipeline.recommend import build_profile, profile_summary
            if args.profile_cmd == "rate":
                if not args.rating and not args.clear:
                    print("请给出自评：不会/了解/熟练，或加 --clear 清除。", file=sys.stderr)
                    return 2
                try:
                    saved = store.set_self_rating(args.skill, None if args.clear else args.rating)
                except ValueError as exc:
                    print(str(exc), file=sys.stderr)
                    return 2
                if args.clear:
                    print(f"已清除 {args.skill} 的自评。")
                else:
                    print(f"已保存自评：{args.skill} = {args.rating}（当前自评：{saved['self_ratings']}）")
                print("运行 profile show 看校准后的掌握度与来源说明。")
                return 0
            if args.profile_cmd == "init":
                role = args.role
                skills = [s.strip() for s in args.skills.split(",") if s.strip()]
                certs = [s.strip() for s in args.target_certs.split(",") if s.strip()]
                if not role and not skills and not certs and sys.stdin.isatty():
                    role = input("目标岗位（如 Agent 开发工程师）：").strip()
                    skills = [s.strip() for s in
                              input("已掌握技能（逗号分隔，如 Python,Java）：").split(",") if s.strip()]
                    certs = [s.strip() for s in
                             input("目标证书代码（逗号分隔，可空）：").split(",") if s.strip()]
                saved = store.set_profile(role=role or None,
                                          my_skills=skills or None,
                                          target_certs=certs or None,
                                          onboarded=True)
                print(f"画像已保存：目标岗位 {saved['role'] or '（未设）'}；"
                      f"已掌握技能 {'、'.join(saved['my_skills']) or '（未设）'}；"
                      f"目标证书 {'、'.join(saved['target_certs']) or '（未设）'}。")
                print("下一步：recommend --explain 看根据你的学习情况推荐什么。")
                return 0
            profile = resolve_profile(config, store)
            built = build_profile(store.all_learning_items(limit=2000),
                                  store.state_map(), profile)
            summary = profile_summary(built)
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0
            prof = summary["profile"]
            print(f"目标岗位：{prof['role'] or '（未设，profile init 设置）'}")
            print(f"已掌握技能（声明）：{'、'.join(prof['my_skills']) or '（未设）'}")
            print(f"目标证书：{'、'.join(prof['target_certs']) or '（未设）'}")
            ratings = prof.get("self_ratings") or {}
            print("技能自评：" + ("、".join(f"{k}={v}" for k, v in ratings.items())
                                 if ratings else "（未设，profile rate <技能> <不会|了解|熟练>）"))
            counts = summary["counts"]
            print(f"学习状态：收藏 {counts['favorites']}，已读 {counts['read']}，"
                  f"学完 {counts['completed']}，不感兴趣 {counts['skipped']}")
            if summary["cold_start"]:
                print("当前是冷启动：还没有学习状态，推荐先按市场热度与岗位需求排序。")
            print("技能掌握度（由学完/已读推断，收藏只算兴趣不算掌握）：")
            for row in summary["skills"]:
                bar = "█" * max(0, round(row["mastery"] * 20))
                gap = "（差距）" if row["gap"] else ""
                print(f"  {row['skill']:<10} {bar:<20} {row['mastery']:.0%} {row['band']}{gap}"
                      f"（{row.get('provenance', '')}）")
            return 0
        if args.cmd == "review":
            if args.tokens and args.tokens[0] == "mark":
                if len(args.tokens) != 3 or args.tokens[2] not in ("remembered", "forgot"):
                    print("用法：review mark <条目id或URL> remembered|forgot", file=sys.stderr)
                    return 2
                found = store.find_item_ref(args.tokens[1])
                if not found:
                    print(f"没找到条目：{args.tokens[1]}。用 list/search 看条目 id。", file=sys.stderr)
                    return 2
                try:
                    updated = store.record_review(found["id"], args.tokens[2] == "remembered")
                except ValueError as exc:
                    print(str(exc), file=sys.stderr)
                    return 2
                review = updated["state"]["review"]
                print(f"已记录{'记得' if args.tokens[2] == 'remembered' else '忘了'}：{found['title']}")
                print(f"下次复习：{review['due_at'][:10]}（间隔档 {review['interval_idx'] + 1}/5，"
                      f"累计复习 {review['count']} 次，遗忘 {review['lapses']} 次）")
                return 0
            queue = store.review_queue(due_only=not args.all)
            if args.json:
                print(json.dumps(queue, ensure_ascii=False, indent=2))
                return 0
            if not queue:
                print("今天没有到期的复习。学完一条后会自动进入 1/3/7/14/30 天复习阶梯。")
                return 0
            print(f"{'全部已排期复习' if args.all else '今日复习'} {len(queue)} 条：")
            for entry in queue:
                print(f"- [{entry['id']}] {entry['title']}（到期 {entry['review_due_at'][:10]}，"
                      f"间隔 {entry['review_interval_days']} 天，遗忘 {entry['review_lapses']} 次）")
                print(f"    {entry['url']}")
            print("记录结果：review mark <id> remembered（记得）/ forgot（忘了）")
            return 0
        if args.cmd == "certs":
            from .collectors.certs import cert_catalog
            from .pipeline.cert_recommend import recommend_certs
            from .skills import enriched_radar
            if args.sample:
                items = load_sample_items()
                profile = {"role": "Agent 开发工程师",
                           "my_skills": ["Python", "Java", "Prompt"],
                           "target_certs": ["AI-103"],
                           "self_ratings": {"Agent": "了解", "Security": "不会"}}
                state_map = {}
            else:
                items = store.all_learning_items(limit=2000)
                if not items:
                    print("库里还没有条目：先运行 collect --sample 或 collect 采集。")
                    return 0
                profile = resolve_profile(config, store)
                state_map = store.state_map()
            certs = cert_catalog()
            # 用库中证书条目的存活状态覆盖目录状态（有则用实测值）
            by_code = {i.extra.get("code"): i for i in items if i.item_type == "cert"}
            for cert in certs:
                src = by_code.get(cert["code"])
                if src:
                    cert["prep_courses"] = src.extra.get("prep_courses") or cert.get("prep_courses") or []
            recs = recommend_certs(items, state_map=state_map, profile=profile,
                                   radar=enriched_radar(items, my_skills=profile.get("my_skills")),
                                   certs=certs, top_n=args.top_n)
            if args.json:
                print(json.dumps(recs, ensure_ascii=False, indent=2))
                return 0
            if not recs:
                print("暂无可推荐证书：先采集证书目录（collect --source certs）。")
                return 0
            print("推荐考取：")
            for rank, cert in enumerate(recs, 1):
                print(f"{rank}. {cert['code']} {cert['title']}（推荐分 {cert['score']}）")
                for reason in cert["reasons"]:
                    print(f"   - {reason}")
            return 0
        if args.cmd == "weekly":
            from .pipeline.route import build_route
            from .pipeline.weekly import build_weekly, render_weekly_markdown
            from .skills import enriched_radar
            if args.sample:
                items = load_sample_items()
                profile = {"role": "Agent 开发工程师",
                           "my_skills": ["Python", "Java", "Prompt"],
                           "target_certs": ["AI-103"]}
                state_map = {}
                health = []
            else:
                items = store.all_learning_items(limit=2000)
                if not items:
                    print("库里还没有条目：先运行 collect --sample 或 collect 采集。")
                    return 0
                profile = resolve_profile(config, store)
                state_map = store.state_map()
                health = store.source_health()
            radar = enriched_radar(items, my_skills=profile.get("my_skills"))
            route = build_route(items, state_map=state_map, profile=profile, radar=radar)
            weekly = build_weekly(items, state_map=state_map, profile=profile,
                                  radar=radar, route=route, health=health)
            text = json.dumps(weekly, ensure_ascii=False, indent=2) if args.json \
                else render_weekly_markdown(weekly)
            if args.output:
                out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8"); print(f"已写入 {args.output}")
            else:
                print(text)
            return 0
        if args.cmd == "state":
            if args.state_cmd == "mark":
                found = store.find_item_ref(args.ref)
                if not found:
                    print(f"没找到条目：{args.ref}。用 list/search 看条目 id，或先 collect。",
                          file=sys.stderr)
                    return 2
                state = {"done": "completed", "skip": "skipped"}.get(args.state, args.state)
                store.set_state(found["id"], state, not args.off)
                labels = {"favorite": "收藏", "read": "已读",
                          "completed": "学完", "skipped": "不感兴趣"}
                print(f"{'已取消' if args.off else '已标记'}{labels[state]}：{found['title']}")
                if state == "completed" and not args.off:
                    print("掌握度已更新，运行 recommend 看解锁的下一步推荐。")
                return 0
            if args.state_cmd == "list":
                payload = store.export_state()
                if args.json:
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                    return 0
                if not payload["states"]:
                    print("暂无学习状态。用 state mark <id> completed/favorite/read/skipped 标记。")
                    return 0
                for entry in payload["states"]:
                    flags = "".join([("⭐" if entry["favorite"] else ""),
                                     ("✓" if entry["read"] else ""),
                                     ("🎓" if entry["completed"] else ""),
                                     ("🚫" if entry["skipped"] else "")])
                    print(f"[{entry['id']}] {flags}{entry['title']}")
                return 0
            if args.state_cmd == "export":
                text = json.dumps(store.export_state(), ensure_ascii=False, indent=2)
                if args.output:
                    out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_text(text, encoding="utf-8")
                    print(f"已导出画像与学习状态到 {args.output}（可在公网页面导入）")
                else:
                    print(text)
                return 0
            if args.state_cmd == "import":
                src = Path(args.source)
                if not src.exists():
                    print(f"导入失败：文件不存在：{src}", file=sys.stderr)
                    return 2
                try:
                    payload = json.loads(src.read_text(encoding="utf-8"))
                    result = store.import_state(payload)
                except (OSError, ValueError) as exc:
                    print(f"导入失败：{exc}", file=sys.stderr)
                    return 2
                print(f"状态导入完成：应用 {result['applied']} 条，"
                      f"库里没找到 {result['missing']} 条（先 collect 再导入可补齐）。")
                return 0
        if args.cmd == "recommend":
            from .pipeline.recommend import recommend_bundle
            if args.sample:
                items = load_sample_items()
                profile = {"role": "Agent 开发工程师",
                           "my_skills": ["Python", "Java", "Prompt"],
                           "target_certs": ["AI-103"], "onboarded": True}
                state_map: dict = {}
                print("（离线演示画像：Agent 开发工程师，已掌握 Python/Java/Prompt，目标证书 AI-103）")
            else:
                items = store.all_learning_items(limit=2000)
                if not items:
                    print("库里还没有条目：先运行 collect --sample 或 collect 采集。")
                    return 0
                profile = resolve_profile(config, store)
                state_map = store.state_map()
            from .rules import load_rules
            bundle = recommend_bundle(items, state_map=state_map, profile=profile,
                                      top_n=args.top_n,
                                      rules=None if args.sample else load_rules(config=config))
            if args.json:
                print(json.dumps(bundle, ensure_ascii=False, indent=2))
                return 0
            prof = bundle["profile"]["profile"]
            print(f"为你推荐（目标岗位 {prof['role'] or '未设'}；"
                  f"已掌握 {'、'.join(prof['my_skills']) or '未设'}"
                  f"{'；冷启动' if bundle['cold_start'] else ''}）：")
            for rank, rec in enumerate(bundle["recommendations"], 1):
                print(f"{rank}. [{rec['title']}]（{rec['platform']} · {rec['difficulty']} · 推荐分 {rec['score']}）")
                print(f"   {rec['url']}")
                for reason in rec["reasons"]:
                    print(f"   - {reason}")
                if args.explain:
                    comp = "，".join(f"{k} {v}" for k, v in rec["components"].items())
                    pen = "，".join(f"{k} -{v}" for k, v in rec["penalties"].items()) or "无"
                    print(f"   分量：{comp}；惩罚：{pen}")
            if bundle["continue_learning"]:
                print("\n继续学习：")
                for entry in bundle["continue_learning"]:
                    print(f"  - {entry['title']}（{entry['reason']}）")
            queue = bundle.get("review_queue") or []
            print(f"\n今日复习 {len(queue)} 条：")
            for entry in queue[:5]:
                print(f"  - {entry['title']}（{entry['reason']}）")
            stale = [r for r in bundle["review_reminders"] if r.get("kind") == "favorite_stale"]
            if stale:
                print("\n收藏待看：")
                for entry in stale[:3]:
                    print(f"  - {entry['title']}（{entry['reason']}）")
            if bundle.get("cert_recommendations"):
                print("\n推荐考取：")
                for cert in bundle["cert_recommendations"][:3]:
                    print(f"  - {cert['code']} {cert['title']}（{cert['reason']}）")
            if bundle["cert_progress"]:
                print("\n证书备考进度：")
                for prog in bundle["cert_progress"][:3]:
                    print(f"  - {prog['label']}" +
                          (f"，下一步：{prog['next']['title']}" if prog.get("next") else ""))
            return 0
        if args.cmd == "route":
            from .config import route_settings
            from .pipeline.route import build_route, render_route_markdown
            from .skills import enriched_radar
            settings = route_settings(config)
            variant = args.variant or settings["variant"]
            hours = args.hours if args.hours is not None else settings["hours_per_week"]
            if args.sample:
                items = load_sample_items()
                profile = {"role": "Agent 开发工程师",
                           "my_skills": ["Python", "Java", "Prompt"],
                           "target_certs": ["AI-103"], "onboarded": True}
                state_map = {}
                print("（离线演示画像：Agent 开发工程师，已掌握 Python/Java/Prompt，目标证书 AI-103）")
            else:
                items = store.all_learning_items(limit=2000)
                if not items:
                    print("库里还没有条目：先运行 collect --sample 或 collect 采集。")
                    return 0
                profile = resolve_profile(config, store)
                state_map = store.state_map()
            from .rules import load_rules
            route = build_route(
                items, state_map=state_map, profile=profile,
                radar=enriched_radar(items, my_skills=profile.get("my_skills")),
                variant=variant, hours_per_week=hours,
                gap_threshold=settings["gap_threshold"],
                rules=None if args.sample else load_rules(config=config))
            if args.json:
                text = json.dumps(route, ensure_ascii=False, indent=2)
            else:
                text = render_route_markdown(route, explain=args.explain)
            if args.output:
                out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8"); print(f"已写入 {args.output}")
            else:
                print(text)
            return 0
        if args.cmd == "fetch-text":
            from .fulltext import PoliteFetcher, backfill_summaries, fetch_full_text
            ft_cfg = config.get("fulltext") or {}
            fetcher = PoliteFetcher(
                min_interval=float(ft_cfg.get("min_interval_seconds", 1.0)),
                timeout=int(ft_cfg.get("timeout_seconds", 12)))
            if args.summaries:
                missing = store.items_missing_summary(limit=args.limit)
                if not missing:
                    print("没有无摘要条目，摘要已齐。")
                    return 0
                print(f"回填 {len(missing)} 条无摘要条目（遵守 robots、逐域限速）…")
                stats = backfill_summaries(missing, fetcher=fetcher, cap=args.limit)
                for item in missing:
                    store.update_summary(item.id, item.summary,
                                         (item.extra or {}).get("summary_fetch"))
                print(f"摘要回填完成：尝试 {stats['attempted']}，填上 {stats['filled']}，"
                      f"robots 拒绝 {stats['robots']}，HTTP 错误 {stats['http_error']}，"
                      f"无可用摘要 {stats['no_summary_found']}，其他失败 {stats['failed']}。"
                      "失败原因已记录，运行 quality 看覆盖率。")
                return 0
            if args.item:
                found = store.find_item_ref(args.item)
                if not found:
                    print(f"没找到条目：{args.item}。用 list/search 看条目 id。", file=sys.stderr)
                    return 2
                targets = [LearningItem.from_dict(found)]
            elif args.all_missing:
                targets = store.items_missing_text(limit=args.limit)
            else:
                print("请指定 --item <id或URL>、--all-missing 或 --summaries。", file=sys.stderr)
                return 2
            if not targets:
                print("没有待抓全文的条目（文章型条目都已有成功全文）。")
                return 0
            ok = failed = 0
            for item in targets:
                result = fetch_full_text(item, fetcher=fetcher)
                store.save_full_text(item.id, result)
                if result["status"] == "ok":
                    ok += 1
                    print(f"✓ {item.title}（{result['chars']} 字，{result['paragraphs']} 段）")
                    if args.show and len(targets) == 1:
                        print("\n" + result["text"][:6000])
                else:
                    failed += 1
                    print(f"✗ {item.title}：{result['status']}（{result.get('reason', '')}）")
            print(f"全文抓取完成：成功 {ok}，失败 {failed}。全文只存本地，search 可搜正文，"
                  "仪表盘点「阅读全文」离线看。")
            return 0
        if args.cmd == "rules":
            from .rules import (describe_rule, load_rules, normalize_rules,
                                rules_file_for, save_rules, test_rules)
            rules_path = rules_file_for(config)
            rules = load_rules(config=config)
            if args.rules_cmd == "list":
                if not rules:
                    print(f"暂无规则（{rules_path} 不存在或为空）。"
                          "用 rules add --action hide --keyword <词> 新增。")
                    return 0
                for rule in rules:
                    state = "启用" if rule["enabled"] else "停用"
                    print(f"[{rule['id']}] {rule['name'] or describe_rule(rule)}"
                          f"（{describe_rule(rule)}，{state}）")
                return 0
            if args.rules_cmd == "add":
                new_rule = {"id": f"rule-{len(rules) + 1}", "name": args.name,
                            "enabled": True,
                            "match": {"keyword": args.keyword, "source": args.source,
                                      "channel": args.channel, "skill": args.skill,
                                      "platform": args.platform},
                            "action": args.action, "tag": args.tag}
                try:
                    rules = normalize_rules(rules + [new_rule])
                except ValueError as exc:
                    print(f"规则不合法：{exc}", file=sys.stderr)
                    return 2
                save_rules(rules, rules_path)
                added = rules[-1]
                print(f"已添加规则 [{added['id']}] {describe_rule(added)}，保存到 {rules_path}。")
                print("运行 rules test 看命中数；信息流/简报/推荐/路线立即生效。")
                return 0
            if args.rules_cmd == "remove":
                kept = [r for r in rules if r["id"] != args.rule_id]
                if len(kept) == len(rules):
                    print(f"没找到规则 {args.rule_id}。用 rules list 看 id。", file=sys.stderr)
                    return 2
                save_rules(kept, rules_path)
                print(f"已删除规则 {args.rule_id}，剩余 {len(kept)} 条。")
                return 0
            if args.rules_cmd == "test":
                items = load_sample_items() if args.sample else store.all_learning_items(limit=2000)
                result = test_rules(items, rules)
                for row in result["rules"]:
                    print(f"[{row['id']}] {row['action']}：命中 {row['hits']} 条"
                          + ("" if row["enabled"] else "（停用）"))
                print(f"合计：隐藏 {result['hidden_count']} 条，置顶 {result['pinned_count']} 条，"
                      f"打标 {result['tagged_count']} 条，静音源 {result['muted_sources'] or '无'}。")
                return 0
            if args.rules_cmd == "export":
                text = json.dumps({"version": 1, "rules": rules},
                                  ensure_ascii=False, indent=2)
                if args.output:
                    out = Path(args.output); out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_text(text, encoding="utf-8")
                    print(f"已导出 {len(rules)} 条规则到 {args.output}")
                else:
                    print(text)
                return 0
            if args.rules_cmd == "import":
                src = Path(args.source)
                if not src.exists():
                    print(f"导入失败：文件不存在：{src}", file=sys.stderr)
                    return 2
                try:
                    payload = json.loads(src.read_text(encoding="utf-8"))
                    imported = normalize_rules(
                        payload.get("rules") if isinstance(payload, dict) else payload)
                except (OSError, ValueError) as exc:
                    print(f"导入失败：{exc}", file=sys.stderr)
                    return 2
                save_rules(imported, rules_path)
                print(f"已导入 {len(imported)} 条规则到 {rules_path}（覆盖原有规则）。")
                return 0
        if args.cmd == "quality":
            from .collectors.courses import (assign_course_primary_skill,
                                             course_skill_coverage)
            from .collectors.rss_aggregator import tag_item
            from .pipeline.quality import quality_metrics
            if args.sample:
                items = load_sample_items()
            else:
                items = store.all_learning_items(limit=5000)
                if not items:
                    print("库里还没有条目：先运行 collect --sample 或 collect 采集。")
                    return 0
            before = quality_metrics(items)
            if args.fix and not args.sample:
                for item in items:
                    tag_item(item)
                    if item.item_type == "course":
                        assign_course_primary_skill(item)
                    store.upsert_item(item)
                from .fulltext import PoliteFetcher, backfill_summaries
                missing = store.items_missing_summary(limit=200)
                if missing:
                    print(f"摘要回填 {len(missing)} 条（联网，遵守 robots）…")
                    stats = backfill_summaries(missing, fetcher=PoliteFetcher(), cap=200)
                    for item in missing:
                        store.update_summary(item.id, item.summary,
                                             (item.extra or {}).get("summary_fetch"))
                    print(f"回填：填上 {stats['filled']}，robots {stats['robots']}，"
                          f"HTTP 错误 {stats['http_error']}，无摘要 {stats['no_summary_found']}。")
                items = store.all_learning_items(limit=5000)
            metrics = quality_metrics(items)
            metrics["course_skill_coverage"] = course_skill_coverage(items)
            if args.json:
                print(json.dumps({"before": before, "after": metrics},
                                 ensure_ascii=False, indent=2))
                return 0
            def _line(label, key, pct_key=None):
                b, a = before.get(key), metrics.get(key)
                if pct_key:
                    return (f"- {label}：{a} 条（{metrics[pct_key]:.1%}）"
                            + (f"，修复前 {b}（{before[pct_key]:.1%}）" if args.fix else ""))
                return f"- {label}：{a}" + (f"（修复前 {b}）" if args.fix else "")
            print("数据质量报告" + ("（修复后）" if args.fix else "") + "：")
            print(f"- 条目总数：{metrics['total']}")
            print(_line("有摘要", "with_summary", "summary_coverage"))
            print(_line("摘要有交代（有摘要或已记录抓取失败）", "summary_accounted",
                        "summary_accounted_coverage"))
            print(_line("有技能标签", "with_skills", "tagging_coverage"))
            print(f"- 未打标按类型：{metrics['untagged_by_type'] or '无'}")
            print(_line("超过 90 天（已降权）", "stale_over_90d"))
            print(_line("超过 180 天（已归档，课程/证书豁免）", "archived_over_180d"))
            thin = {s: c["alive"] for s, c in metrics["course_skill_coverage"].items()
                    if c["alive"] < 3}
            print(f"- 课程存活主课程 <3 的技能：{thin or '无'}")
            print("- 每技能存活主课程：" + "、".join(
                f"{s} {c['alive']}/{c['total']}"
                for s, c in metrics["course_skill_coverage"].items()))
            if not args.fix:
                print("运行 quality --fix 可重打标落库并回填摘要。")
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
