"""MCP 官方注册表采集器：新注册/更新的 MCP Server（工具信号）。

官方公开 API：GET https://registry.modelcontextprotocol.io/v0/servers
无需鉴权。每个 Server 是一条 tool 类条目，直接对应 Agent 工具调用技能。
"""
from __future__ import annotations

import argparse
import json
import urllib.parse
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem, is_safe_http_url
from .rss_aggregator import tag_item

API = "https://registry.modelcontextprotocol.io/v0/servers"
REGISTRY_META = "io.modelcontextprotocol.registry/official"

SAMPLE_SERVERS = {"servers": [{
    "server": {"name": "ac.compare/air-conditioners",
               "title": "compare.ac: US air conditioner, heat pump and space heater prices",
               "description": "US air conditioners, heat pumps and space heaters in stock, with dated store prices and room sizing.",
               "version": "1.0.0", "websiteUrl": "https://compare.ac/ai-assistants",
               "remotes": [{"type": "streamable-http", "url": "https://compare.ac/api/mcp"}]},
    "_meta": {REGISTRY_META: {"status": "active", "publishedAt": "2026-11-26T09:35:04Z",
                              "updatedAt": "2026-11-26T09:35:04Z", "isLatest": True}},
}]}


def parse_servers(data: dict, limit: int = 15) -> list[LearningItem]:
    items = []
    for entry in (data.get("servers") or [])[:max(1, int(limit))]:
        server = entry.get("server") or {}
        name = str(server.get("name") or "")
        if not name:
            continue
        meta = (entry.get("_meta") or {}).get(REGISTRY_META) or {}
        website = server.get("websiteUrl") or ""
        # 用注册表条目 URL 作条目链接：每服务器唯一，避免多服务器共用官网首页被去重合并
        url = f"https://registry.modelcontextprotocol.io/v0/servers/{urllib.parse.quote(name, safe='')}"
        remotes = server.get("remotes") or []
        transport = remotes[0].get("type", "") if remotes and isinstance(remotes[0], dict) else ""
        item = LearningItem(
            title=server.get("title") or f"MCP Server：{name}",
            url=url, source="mcp_registry", source_type="tool", platform="MCP 注册表",
            summary=(server.get("description") or "")[:400],
            tags=["MCP", "Agent", "Tool"],
            published_at=meta.get("updatedAt") or meta.get("publishedAt") or "",
            extra={"server_name": name, "version": server.get("version") or "",
                   "transport": transport, "status": meta.get("status") or "",
                   "registry_url": url,
                   "website_url": website if is_safe_http_url(website) else ""})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def fetch_mcp_registry(limit: int = 15, timeout: int = 15) -> list[LearningItem]:
    limit = max(1, min(100, int(limit)))
    body = fetch_bytes(f"{API}?limit={limit}&version=latest", timeout=timeout,  # 只取每服务器最新版，避免同名多版本占位
                       headers={"User-Agent": "LearningRouter/1.0"})
    return parse_servers(json.loads(body.decode("utf-8")), limit)


def sample_items() -> list[LearningItem]:
    return parse_servers(SAMPLE_SERVERS)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="MCP 官方注册表采集")
    p.add_argument("--limit", type=int, default=15)
    p.add_argument("--sample", action="store_true")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_mcp_registry(args.limit)
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    text = json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已写入 {args.output}，共 {len(items)} 条")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
