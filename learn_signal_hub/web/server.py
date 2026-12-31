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
  GET  /api/briefs                    简报列表（数据库 briefs 表，不含全文；公开只读）
  GET  /api/briefs/<YYYY-MM-DD>       某天简报全文 + top + 岗位雷达（公开只读）
  GET  /api/health                    健康检查（含公网模式标记与简报数）
  GET  /api/stats /api/tags           统计与标签
  GET  /api/radar?region=domestic    岗位技能雷达（all/domestic/overseas）
  GET  /api/review?due=1              SRS 复习队列
  POST /api/review                    记录复习 {id, result: remembered|forgot}
  GET  /api/weekly                    学习周报
  GET  /api/certs/recommend           证书推荐 Top 3
  GET  /api/events                    同一事件聚合
  GET  /api/sources                   来源健康（含 14 天历史/7 天成功率）
  GET  /api/path?topic=AI             学习路径（简版，按难度排序）
  GET  /api/route?variant=full&hours=5 完整推荐路线（分阶段/自适应/周计划）
  GET  /api/recommend                 个性化推荐（推荐/继续学习/复习/证书进度/画像）
  GET  /api/profile                   学习画像与技能掌握度
  POST /api/profile                   设置画像 {role, my_skills, target_certs}
  POST /api/state                     设置学习状态 {id|url, state, value}
  GET  /api/state/export              导出画像+状态 JSON
  POST /api/state/import              导入画像+状态 JSON
  GET  /api/items/<id>/text           全文（本地阅读；?fetch=1 触发抓取）
  GET  /api/rules                     规则列表（rules.json）
  POST /api/rules                     保存规则 {rules:[...]}
  GET  /api/quality                   数据质量指标
  GET  /api/graph                     技能图谱（分层布局+节点详情）
  POST /api/collect                   {"sample": true} 采集并入库
  POST /api/add                       {"url":..., "title":...} 手动添加收藏
只绑定本机使用；不要把这个开发服务器直接暴露到公网。
例外：设置环境变量 LEARNING_ROUTER_PUBLIC_MODE=1 时进入公网模式，
此时只开放 /api/briefs* 只读接口与 /api/health，其余接口与所有 POST
一律 403，才可部署到 Railway 等公网环境（简报接口带 CORS 白名单，
仅允许 https://xiyangsuna.github.io 跨域读取）。
"""
from __future__ import annotations

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from ..collectors import SOURCE_NAMES, collect_all, collect_all_detailed
from ..config import (interest_weights, load_config, resolve_profile,
                      my_skills as config_my_skills)
from ..models import LearningItem, is_safe_http_url
from ..pipeline.daily_brief import render_brief
from ..pipeline.learning import learning_path, make_card
from ..pipeline.scoring import rank_items
from ..storage import DEFAULT_DB, LearningStore

STATIC = Path(__file__).resolve().parent / "static" / "index.html"
MAX_BODY_BYTES = 1024 * 1024  # POST body 上限 1MB，防超大请求撑爆内存
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self'; frame-ancestors 'none'"),
}


# 公网模式（部署到 Railway 等公网环境时开启）：只开放简报只读接口
# GET /api/briefs、GET /api/briefs/<日期> 与健康检查 GET /api/health，
# 其余接口（含收藏/笔记/画像等全部个人接口与所有 POST）一律 403，
# 避免把单用户无鉴权的本地服务原样暴露到公网。
PUBLIC_MODE_ENV = "LEARNING_ROUTER_PUBLIC_MODE"
# 允许跨域读取简报接口的公网站点来源（GitHub Pages），仅此一个。
BRIEF_CORS_ORIGIN = "https://xiyangsuna.github.io"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def public_mode() -> bool:
    return os.environ.get(PUBLIC_MODE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


class BadRequest(Exception):
    """请求不合法，返回 400 JSON 而不是断开连接。"""


def _parse_limit(raw) -> int:
    if raw is None:
        return 100
    try:
        return max(1, min(500, int(raw)))
    except (TypeError, ValueError):
        raise BadRequest("limit 必须是整数")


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
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            if content_type.startswith("application/json"):
                self.send_header("Cache-Control", "no-store")
            # 简报只读接口允许 GitHub Pages 站点跨域读取（仅限该来源）
            req_path = urlparse(self.path).path if getattr(self, "path", None) else ""
            if req_path.startswith("/api/briefs") and \
                    self.headers.get("Origin") == BRIEF_CORS_ORIGIN:
                self.send_header("Access-Control-Allow-Origin", BRIEF_CORS_ORIGIN)
                self.send_header("Vary", "Origin")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _body_json(self) -> dict:
            """解析 POST JSON body：限大小、限类型，非法一律 400。

            要求 Content-Type 为 application/json：跨站简单请求只能用
            text/plain 等类型，这样能挡住任意网页对本机服务的 CSRF 式 POST；
            带 Origin 头时还要求与 Host 同源。
            """
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            if content_type != "application/json":
                raise BadRequest("POST 需要 Content-Type: application/json")
            origin = self.headers.get("Origin")
            if origin:
                origin_host = urlparse(origin).netloc
                if origin_host and origin_host != self.headers.get("Host", ""):
                    raise BadRequest("跨站请求被拒绝")
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length) if raw_length is not None else 0
            except ValueError:
                raise BadRequest("Content-Length 不合法")
            if length < 0:
                raise BadRequest("Content-Length 不合法")
            if length > MAX_BODY_BYTES:
                raise BadRequest("请求体过大")
            if not length:
                return {}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise BadRequest("请求体不是合法 JSON")
            if not isinstance(data, dict):
                raise BadRequest("请求体必须是 JSON 对象")
            return data

        def _rules(self):
            from ..rules import load_rules
            try:
                return load_rules(config=config)
            except Exception:
                return []

        def _ranked_dicts(self, items, show_hidden: bool = False,
                          include_archived: bool = False):
            from ..collectors.courses import (assign_course_primary_skill,
                                              primary_skill_of)
            from ..collectors.rss_aggregator import tag_item
            from ..pipeline.events import cluster_events
            from ..pipeline.quality import age_days, is_archived
            from ..rules import apply_rules
            from ..skills import region_of
            for item in items:
                tag_item(item)
                if item.item_type == "course":
                    assign_course_primary_skill(item)
            personal = store.personal_tag_weights()
            ranked = rank_items(items, weights, personal_weights=personal)
            events, item_event = cluster_events(items)
            event_by_id = {e["id"]: e for e in events}
            text_status = store.full_text_status_map()
            rules_result = apply_rules(items, self._rules())
            hidden_ids = set(rules_result["hidden_ids"])
            pinned_ids = set(rules_result["pinned_ids"])
            out = []
            for item, score in ranked:
                data = item.to_dict()
                data["score"] = score
                data["favorite"] = bool(item.extra.get("favorite"))
                data["read"] = bool(item.extra.get("read"))
                data["completed"] = bool(item.extra.get("completed"))
                data["skipped"] = bool(item.extra.get("skipped"))
                data["state"] = item.extra.get("state", {})
                data["feedback"] = item.extra.get("feedback", 0)
                data["event_id"] = item_event.get(item.id, "")
                data["event_count"] = event_by_id.get(data["event_id"], {}).get("count", 1)
                data["archived"] = is_archived(item)
                age = age_days(item)
                data["age_days"] = round(age, 1) if age is not None else None
                data["hidden_by_rule"] = item.id in hidden_ids
                data["pinned"] = item.id in pinned_ids
                fetch = (item.extra or {}).get("summary_fetch") or {}
                data["summary_status"] = "ok" if item.summary.strip() \
                    else str(fetch.get("status") or "missing")
                data["full_text"] = text_status.get(item.id)
                if item.item_type == "job":
                    data["region"] = region_of(item)
                if item.item_type == "course":
                    data["primary_skill"] = primary_skill_of(item)
                if data["hidden_by_rule"] and not show_hidden:
                    continue
                if data["archived"] and not include_archived:
                    continue
                out.append(data)
            out.sort(key=lambda d: (0 if d["pinned"] else 1, -d["score"]))
            out_meta = {"hidden_count": rules_result["hidden_count"],
                        "archived_count": sum(1 for i in items if is_archived(i)),
                        "pinned_ids": rules_result["pinned_ids"]}
            return out, out_meta

        def do_GET(self):
            try:
                self._get()
            except BadRequest as exc:
                self._send(400, {"error": str(exc)})
            except Exception:
                self._send(500, {"error": "服务器内部错误"})

        def do_HEAD(self):
            self.do_GET()

        def do_OPTIONS(self):
            # 简报接口的 CORS 预检：只对白名单来源、只对 /api/briefs 放行
            path = urlparse(self.path).path
            if path.startswith("/api/briefs") and \
                    self.headers.get("Origin") == BRIEF_CORS_ORIGIN:
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", BRIEF_CORS_ORIGIN)
                self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Max-Age", "86400")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._send(404, {"error": "not found"})

        def _get(self):
            parsed = urlparse(self.path)
            path, query = parsed.path, {k: v[0] for k, v in parse_qs(parsed.query).items()}
            # ---- 公开只读接口（公网模式下也开放） ----
            if path == "/api/health":
                return self._send(200, {"ok": True,
                                        "public_mode": public_mode(),
                                        "briefs": len(store.list_briefs(limit=365))})
            if path == "/api/briefs":
                try:
                    limit = _parse_limit(query.get("limit") or 30)
                except BadRequest:
                    limit = 30
                briefs = store.list_briefs(limit=limit)
                return self._send(200, {"briefs": briefs, "count": len(briefs),
                                        "message": "" if briefs else "暂无简报数据"})
            if path.startswith("/api/briefs/"):
                date = unquote(path[len("/api/briefs/"):]).strip("/")
                if not _DATE_RE.match(date):
                    return self._send(400, {"brief": None, "date": date,
                                            "message": "日期格式应为 YYYY-MM-DD"})
                brief = store.get_brief(date)
                if brief is None:
                    return self._send(200, {
                        "brief": None, "date": date,
                        "message": "该日期暂无简报",
                        "available": [b["date"] for b in store.list_briefs(limit=30)]})
                return self._send(200, {"brief": brief})
            # ---- 公网模式：其余接口（个人数据/写操作）全部关闭 ----
            if public_mode():
                return self._send(403, {"error": "公网模式下仅开放简报只读接口"})
            if path in ("/", "/index.html"):
                if STATIC.exists():
                    return self._send(200, STATIC.read_bytes(), "text/html; charset=utf-8")
                return self._send(200, "<h1>LearningRouter</h1>", "text/html; charset=utf-8")
            if path == "/api/items":
                item_type = query.get("item_type", "")
                if item_type and item_type not in (
                        "news", "paper", "project", "course", "cert", "job", "tool", "video"):
                    raise BadRequest("item_type 不合法")
                include_archived = query.get("archived") in ("1", "true")
                rows = store.list_items(
                    search=query.get("search", ""), tag=query.get("tag", ""),
                    source=query.get("source", ""),
                    item_type=item_type, platform=query.get("platform", ""),
                    favorite=(query["favorite"] == "1") if "favorite" in query else None,
                    read=(query["read"] == "1") if "read" in query else None,
                    limit=_parse_limit(query.get("limit")),
                    include_archived=True)
                items = []
                for row in rows:
                    item = LearningItem.from_dict(row)
                    item.extra.update({"favorite": row["favorite"], "read": row["read"],
                                       "completed": row["completed"],
                                       "skipped": row["skipped"], "state": row["state"],
                                       "feedback": row["feedback"]})
                    items.append(item)
                ranked, meta = self._ranked_dicts(
                    items, show_hidden=query.get("show_hidden") in ("1", "true"),
                    include_archived=include_archived)
                return self._send(200, {"items": ranked, "total": len(ranked),
                                        "meta": meta})
            if path.startswith("/api/items/"):
                parts = path.strip("/").split("/")
                if len(parts) == 4 and parts[3] == "text":
                    item_id = unquote(parts[2])
                    data = store.get(item_id)
                    if not data:
                        return self._send(404, {"error": "条目不存在"})
                    stored = store.get_full_text(item_id)
                    if query.get("fetch") in ("1", "true") and (
                            not stored or stored.get("status") != "ok"):
                        from ..fulltext import fetch_full_text
                        item = LearningItem.from_dict(data)
                        result = fetch_full_text(item)
                        store.save_full_text(item_id, result)
                        stored = store.get_full_text(item_id)
                    if not stored:
                        return self._send(200, {
                            "item_id": item_id, "status": "not_fetched",
                            "text": "", "blocks": [], "chars": 0,
                            "excerpt": data.get("summary") or "",
                            "url": data.get("url") or "",
                            "note": "尚未抓取全文；点「抓取全文」或运行 CLI fetch-text"})
                    return self._send(200, {
                        "item_id": item_id, **stored,
                        "excerpt": data.get("summary") or "",
                        "url": data.get("url") or "",
                        "note": "全文仅存本地供个人阅读，版权归原站"})
                if len(parts) != 3:
                    return self._send(404, {"error": "not found"})
                item_id = unquote(parts[2])
                data = store.get(item_id)
                if not data:
                    return self._send(404, {"error": "条目不存在"})
                data["card"] = make_card(LearningItem.from_dict(data))
                return self._send(200, data)
            if path == "/api/rules":
                from ..rules import describe_rule, test_rules
                rules = self._rules()
                items = store.all_learning_items(limit=2000)
                return self._send(200, {
                    "rules": [{**r, "description": describe_rule(r)} for r in rules],
                    "test": test_rules(items, rules)})
            if path == "/api/quality":
                from ..collectors.courses import course_skill_coverage
                from ..pipeline.quality import quality_metrics
                items = store.all_learning_items(limit=5000)
                metrics = quality_metrics(items)
                metrics["course_skill_coverage"] = course_skill_coverage(items)
                return self._send(200, {"quality": metrics})
            if path == "/api/graph":
                from ..pipeline.route import build_route
                from ..pipeline.skill_graph import build_skill_graph
                from ..skills import enriched_radar
                items = store.all_learning_items(limit=2000)
                profile = resolve_profile(config, store)
                radar = enriched_radar(items, my_skills=profile.get("my_skills"))
                route = build_route(items, state_map=store.state_map(),
                                    profile=profile, radar=radar,
                                    rules=self._rules())
                return self._send(200, {"skill_graph": build_skill_graph(
                    items, state_map=store.state_map(), profile=profile,
                    radar=radar, route=route)})
            if path == "/api/brief":
                items = store.all_learning_items()
                personal = store.personal_tag_weights()
                ranked, meta = self._ranked_dicts(items)
                return self._send(200, {
                    "markdown": render_brief(items, weights, personal_weights=personal,
                                             profile=resolve_profile(config, store),
                                             state_map=store.state_map(),
                                             health=store.source_health(),
                                             rules=self._rules()),
                    "items": ranked[:10], **meta})
            if path == "/api/profile":
                from ..pipeline.recommend import build_profile, profile_summary
                profile = resolve_profile(config, store)
                built = build_profile(store.all_learning_items(limit=2000),
                                      store.state_map(), profile)
                return self._send(200, profile_summary(built))
            if path == "/api/recommend":
                from ..pipeline.recommend import recommend_bundle
                top_n = _parse_limit(query.get("top_n") or 6)
                items = store.all_learning_items(limit=2000)
                bundle = recommend_bundle(
                    items, state_map=store.state_map(),
                    profile=resolve_profile(config, store), top_n=top_n,
                    rules=self._rules())
                return self._send(200, bundle)
            if path == "/api/review":
                from ..pipeline.recommend import review_queue
                due_only = query.get("due", "1") not in ("0", "false", "all")
                items = store.all_learning_items(limit=2000)
                queue = review_queue(items, state_map=store.state_map(),
                                     due_only=due_only,
                                     limit=_parse_limit(query.get("limit") or 50))
                return self._send(200, {"review_queue": queue, "due_count": len(queue),
                                        "interval_days": [1, 3, 7, 14, 30]})
            if path == "/api/weekly":
                from ..pipeline.route import build_route
                from ..pipeline.weekly import build_weekly
                from ..skills import enriched_radar
                items = store.all_learning_items(limit=2000)
                profile = resolve_profile(config, store)
                radar = enriched_radar(items, my_skills=profile.get("my_skills"))
                route = build_route(items, state_map=store.state_map(), profile=profile,
                                    radar=radar)
                return self._send(200, {"weekly": build_weekly(
                    items, state_map=store.state_map(), profile=profile, radar=radar,
                    route=route, health=store.source_health())})
            if path == "/api/certs/recommend":
                from ..collectors.certs import cert_catalog
                from ..pipeline.cert_recommend import recommend_certs
                from ..pipeline.route import build_route
                from ..skills import enriched_radar
                items = store.all_learning_items(limit=2000)
                profile = resolve_profile(config, store)
                radar = enriched_radar(items, my_skills=profile.get("my_skills"))
                route = build_route(items, state_map=store.state_map(), profile=profile,
                                    radar=radar)
                return self._send(200, {"cert_recommendations": recommend_certs(
                    items, state_map=store.state_map(), profile=profile, radar=radar,
                    certs=cert_catalog(), route=route,
                    top_n=_parse_limit(query.get("top_n") or 3))})
            if path == "/api/events":
                from ..pipeline.events import cluster_events, event_metrics
                items = store.all_learning_items(limit=2000)
                events, item_event = cluster_events(items, state_map=store.state_map())
                return self._send(200, {"events": events, "item_event": item_event,
                                        "metrics": event_metrics(items, events)})
            if path == "/api/state/export":
                return self._send(200, store.export_state())
            if path == "/api/stats":
                return self._send(200, store.stats())
            if path == "/api/radar":
                from ..skills import (enriched_radar, filter_jobs_by_region,
                                      normalize_region, radar_non_skill,
                                      radar_regions, skill_gap)
                region = normalize_region(query.get("region") or "all")
                store.backfill_job_signals()
                items = store.all_learning_items(limit=2000)
                mine = config_my_skills(config)
                trend = store.job_radar_trend(region=region)
                rows = enriched_radar(items, my_skills=mine, region=region)
                # 趋势优先用历史表（跨采集积累），条目现算兜底
                for row in rows:
                    if row["skill"] in trend["skills"]:
                        row["trend"] = trend["skills"][row["skill"]]
                        row["delta7"] = trend["delta7"].get(row["skill"], row.get("delta7"))
                return self._send(200, {"radar": rows, "region": region,
                                        "radar_regions": radar_regions(items, my_skills=mine),
                                        "skill_gap": skill_gap(items, mine, region=region),
                                        "radar_non_skill": radar_non_skill(items, region=region),
                                        "trend_days": trend["days"],
                                        "jobs": len(filter_jobs_by_region(items, region))})
            if path == "/api/sources":
                return self._send(200, {"sources": store.source_health(),
                                        "channels": store.stats()["by_type"]})
            if path == "/api/tags":
                return self._send(200, {"tags": store.stats()["tags"]})
            if path == "/api/route":
                from ..config import route_settings
                from ..pipeline.route import build_route
                from ..skills import enriched_radar
                settings = route_settings(config)
                variant = str(query.get("variant") or settings["variant"]).lower()
                if variant not in ("full", "fast"):
                    raise BadRequest("variant 必须是 full 或 fast")
                try:
                    hours = float(query.get("hours") or settings["hours_per_week"])
                except (TypeError, ValueError):
                    raise BadRequest("hours 必须是数字")
                if not (0 < hours <= 80):
                    raise BadRequest("hours 必须在 0 到 80 之间")
                items = store.all_learning_items(limit=2000)
                profile = resolve_profile(config, store)
                route = build_route(
                    items, state_map=store.state_map(), profile=profile,
                    radar=enriched_radar(items, my_skills=profile.get("my_skills")),
                    variant=variant, hours_per_week=hours,
                    gap_threshold=settings["gap_threshold"],
                    rules=self._rules())
                return self._send(200, {"route": route})
            if path == "/api/path":
                from ..skills import skill_gap
                items = store.all_learning_items()
                profile = resolve_profile(config, store)
                gaps = [g["skill"] for g in skill_gap(items, profile["my_skills"])]
                return self._send(200, {"path": learning_path(
                    items, topic=query.get("topic", ""),
                    interests=list(weights), gap_skills=gaps,
                    state_map=store.state_map())})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                self._post()
            except BadRequest as exc:
                self._send(400, {"error": str(exc)})
            except Exception:
                self._send(500, {"error": "服务器内部错误"})

        def _post(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if public_mode():
                return self._send(403, {"error": "公网模式下不开放写接口"})
            body = self._body_json()
            if path == "/api/profile":
                def _str_list(value, name):
                    if value is None:
                        return None
                    if not isinstance(value, list) or not all(
                            isinstance(v, str) for v in value):
                        raise BadRequest(f"{name} 必须是字符串数组")
                    return [v.strip()[:60] for v in value if v.strip()][:40]
                role = body.get("role")
                if role is not None and not isinstance(role, str):
                    raise BadRequest("role 必须是字符串")
                ratings = body.get("self_ratings")
                if ratings is not None and not isinstance(ratings, dict):
                    raise BadRequest("self_ratings 必须是对象")
                saved = store.set_profile(
                    role=(role.strip()[:80] if isinstance(role, str) else None),
                    my_skills=_str_list(body.get("my_skills"), "my_skills"),
                    target_certs=_str_list(body.get("target_certs"), "target_certs"),
                    self_ratings=ratings,
                    onboarded=True)
                return self._send(200, {"profile": saved})
            if path == "/api/review":
                ref = body.get("id") or body.get("url") or body.get("ref")
                if not ref or not isinstance(ref, str):
                    raise BadRequest("缺少条目 id 或 url")
                result = str(body.get("result") or "")
                if result not in ("remembered", "forgot"):
                    raise BadRequest("result 必须是 remembered 或 forgot")
                found = store.find_item_ref(ref)
                if not found:
                    return self._send(404, {"error": "条目不存在"})
                try:
                    updated = store.record_review(found["id"], result == "remembered")
                except ValueError as exc:
                    raise BadRequest(str(exc))
                review = dict(updated["state"]["review"])
                from ..storage import REVIEW_INTERVAL_DAYS as _RID
                review["interval_days"] = _RID[max(0, min(len(_RID) - 1, int(review.get("interval_idx") or 0)))]
                return self._send(200, {"item": updated, "review": review})
            if path == "/api/state":
                ref = body.get("id") or body.get("url") or body.get("ref")
                if not ref or not isinstance(ref, str):
                    raise BadRequest("缺少条目 id 或 url")
                found = store.find_item_ref(ref)
                if not found:
                    return self._send(404, {"error": "条目不存在"})
                state = str(body.get("state") or "")
                value = body.get("value", True)
                if not isinstance(value, bool):
                    raise BadRequest("value 必须是布尔值")
                try:
                    store.set_state(found["id"], state, value)
                except ValueError as exc:
                    raise BadRequest(str(exc))
                return self._send(200, store.get(found["id"]))
            if path == "/api/state/import":
                try:
                    result = store.import_state(body)
                except ValueError as exc:
                    raise BadRequest(str(exc))
                return self._send(200, result)
            if path == "/api/rules":
                from ..rules import (describe_rule, normalize_rules, rules_file_for,
                                     save_rules, test_rules)
                raw = body.get("rules")
                if not isinstance(raw, list):
                    raise BadRequest("rules 必须是数组")
                try:
                    rules = normalize_rules(raw)
                except ValueError as exc:
                    raise BadRequest(str(exc))
                save_rules(rules, rules_file_for(config))
                items = store.all_learning_items(limit=2000)
                return self._send(200, {
                    "rules": [{**r, "description": describe_rule(r)} for r in rules],
                    "test": test_rules(items, rules)})
            if path == "/api/collect":
                sources = body.get("sources")
                if sources is not None and (
                        not isinstance(sources, list)
                        or not all(isinstance(x, str) and x in SOURCE_NAMES
                                   for x in sources)):
                    raise BadRequest(f"sources 必须是 {SOURCE_NAMES} 的子集")
                sample = bool(body.get("sample"))
                items, errors, stats = collect_all_detailed(
                    config, sources=sources, sample=sample)
                result = store.upsert_items(items)
                if not sample:
                    for source, stat in stats.items():
                        store.record_source_run(source, bool(stat.get("ok")),
                                                int(stat.get("count") or 0),
                                                float(stat.get("latency_ms") or 0),
                                                errors.get(source, ""))
                    store.backfill_job_signals()
                return self._send(200, {**result, "errors": errors, "stats": stats})
            if path == "/api/add":
                url = body.get("url")
                if not url or not isinstance(url, str):
                    return self._send(400, {"error": "缺少 url"})
                if not is_safe_http_url(url):
                    return self._send(400, {"error": "url 必须是 http/https 地址"})
                tags = body.get("tags") or []
                if not isinstance(tags, list) or not all(
                        isinstance(t, str) for t in tags):
                    return self._send(400, {"error": "tags 必须是字符串数组"})
                item = LearningItem(
                    title=str(body.get("title") or url)[:500], url=url,
                    source="favorites", summary=str(body.get("summary", ""))[:2000],
                    tags=tags[:20], extra={"favorite": True})
                store.upsert_item(item)
                store.set_favorite(item.id, True)
                return self._send(201, store.get(item.id))
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "items"]:
                item_id, action = unquote(parts[2]), parts[3]
                if not store.get(item_id):
                    return self._send(404, {"error": "条目不存在"})
                if action in ("favorite", "read", "completed", "skipped"):
                    value = body.get(action, True)
                    if not isinstance(value, bool):
                        raise BadRequest(f"{action} 必须是布尔值")
                    store.set_state(item_id, action, value)
                elif action == "feedback":
                    value = body.get("value", 0)
                    if value not in (1, -1, 0) or isinstance(value, bool):
                        raise BadRequest("value 必须是 1、-1 或 0")
                    store.set_feedback(item_id, int(value))
                elif action == "notes":
                    text = str(body.get("body", "")).strip()
                    if not text:
                        return self._send(400, {"error": "笔记内容不能为空"})
                    note = store.add_note(item_id, text[:5000])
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
