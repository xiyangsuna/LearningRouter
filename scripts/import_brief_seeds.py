#!/usr/bin/env python3
"""把已有简报种子导入后端数据库 briefs 表（验证数据库路线用）。

来源两类：
1. docs/data.json 的当天简报（brief_top / brief_markdown / job_radar），
   日期取 data.json 的上海日期口径（generated_at 换算 Asia/Shanghai）。
2. 每日 09:00 定时任务留下的 Markdown 简报文件目录（--briefs-dir），
   文件名即日期 YYYY-MM-DD.md；这类种子只有全文，top/job_radar 为空，
   source 标注为「每日任务简报」。

用法：
  python3 scripts/import_brief_seeds.py --db data/learning_router.db \
      --data-json docs/data.json \
      --briefs-dir ~/workspace/goals/learningrouter/briefs

幂等：同日重复导入覆盖同一条记录。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.site import brief_payload_from_site_data  # noqa: E402
from learn_signal_hub.storage import LearningStore  # noqa: E402


def import_data_json(store: LearningStore, path: Path) -> dict | None:
    if not path.exists():
        print(f"跳过：{path} 不存在")
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("brief_markdown"):
        print(f"跳过：{path} 没有 brief_markdown")
        return None
    payload = brief_payload_from_site_data(data)
    saved = store.save_brief(
        payload["date"], payload["markdown"], title=payload["title"],
        top=payload["top"], job_radar=payload["job_radar"],
        generated_at=payload["generated_at"], source="site-data")
    print(f"已导入 data.json 简报：{saved['date']}（top {len(saved['top'])} 条）")
    return saved


def import_brief_files(store: LearningStore, briefs_dir: Path) -> list[dict]:
    saved_all = []
    if not briefs_dir.exists():
        print(f"跳过：简报目录不存在 {briefs_dir}")
        return saved_all
    for path in sorted(briefs_dir.glob("????-??-??.md")):
        date = path.stem
        markdown = path.read_text(encoding="utf-8")
        first = next((ln.strip().lstrip("# ").strip()
                      for ln in markdown.splitlines() if ln.strip()), "")
        # 同一天可能已有 data.json 导入的记录（带 top/雷达）：全文以任务
        # 简报为准，top/雷达保留已有数据，不互相覆盖丢字段。
        existing = store.get_brief(date) or {}
        saved = store.save_brief(
            date, markdown, title=first or f"每日学习简报 · {date}",
            top=existing.get("top") or [], job_radar=existing.get("job_radar") or [],
            generated_at=existing.get("generated_at") or "",
            source="每日任务简报")
        print(f"已导入任务简报：{saved['date']}（{path.name}，top 为空）")
        saved_all.append(saved)
    return saved_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入简报种子到 briefs 表")
    parser.add_argument("--db", default="data/learning_router.db",
                        help="SQLite 数据库路径（默认 data/learning_router.db）")
    parser.add_argument("--data-json", default="docs/data.json",
                        help="站点 data.json 路径（默认 docs/data.json）")
    parser.add_argument("--briefs-dir", default="",
                        help="每日任务简报 Markdown 目录（文件名 YYYY-MM-DD.md）")
    args = parser.parse_args(argv)
    with LearningStore(args.db) as store:
        import_data_json(store, Path(args.data_json))
        if args.briefs_dir:
            import_brief_files(store, Path(args.briefs_dir).expanduser())
        briefs = store.list_briefs(limit=365)
    print(f"briefs 表共 {len(briefs)} 条："
          + "、".join(b["date"] for b in briefs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
