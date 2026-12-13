# API 说明

本地 Web 服务（`python3 -m learn_signal_hub.cli serve --port 8000`）提供的 JSON API。本地单用户、无鉴权，不要暴露公网。POST 必须带 `Content-Type: application/json`（挡跨站简单请求），参数不合法返回 400 JSON；响应带安全头（nosniff / X-Frame-Options / CSP）。

## 条目

```text
GET /api/items?search=Agent&tag=AI&source=github&item_type=job&platform=GitHub&favorite=1&read=0&limit=50
→ {"items": [{id, title, url, source, source_type, platform, item_type, summary,
              author, tags, skills, job_skills, published_at, heat, score,
              favorite, read, feedback, ...}], "total": n}
   items 已按评分（含个人化）从高到低排序
   item_type 取八类之一：news/paper/project/course/cert/job/tool/video（不合法返回 400）

GET /api/items/<id>
→ 条目详情，含 notes（笔记列表）和 card（学习卡片：one_liner/key_points/why/
  prerequisites/difficulty/exercises）
```

## 个人状态（POST，JSON body）

```text
POST /api/items/<id>/favorite   {"favorite": true}
POST /api/items/<id>/read       {"read": true}
POST /api/items/<id>/feedback   {"value": 1}        # 1 喜欢 / -1 不喜欢 / 0 取消
POST /api/items/<id>/notes      {"body": "笔记"}     # 201 返回新笔记
→ 返回更新后的条目详情；条目不存在返回 404
```

## 简报 / 统计 / 路径

```text
GET /api/brief            → {"markdown": "...", "items": [排名前10]}（简报含分频道小节与岗位雷达）
GET /api/stats            → {total, by_source, by_type, by_platform, tags, favorites, read, notes}
GET /api/tags             → {"tags": {标签: 条数}}
GET /api/path?topic=AI    → {"path": [{step, title, url, difficulty, score, goal}]}（只含可学类型，简版）
GET /api/route?variant=full&hours=5 → {"route": {stages, steps, progress, weekly_plan, skill_summaries, notes}}（完整分阶段路线）
GET /api/radar            → {"radar": [{skill, mentions, share, trend[14], delta7, gap}], "skill_gap": [...], "radar_non_skill": [...], "jobs": n}  岗位技能雷达（含 14 天趋势与技能差距；English 等软性要求在 radar_non_skill，不进排名）
GET /api/sources          → {"sources": [{source, items, healthy, last_ok_at, last_error}],
                              "channels": {item_type: 条数}}  来源健康
```

## 采集与添加

```text
POST /api/collect  {"sample": true}                  # 离线样例采集入库
POST /api/collect  {"sources": ["arxiv", "v2ex", "jobs", "huggingface"]}  # 联网采集指定源
   源名见 SOURCE_NAMES：github/rss/arxiv/hackernews/v2ex/reddit/video/favorites/
   huggingface/mcp_registry/producthunt/courses/jobs/certs/github_releases
→ {"inserted": n, "updated": n, "total": n, "errors": {源: 错误}}

POST /api/add      {"url": "...", "title": "...", "summary": "...", "tags": ["AI"]}
→ 201 返回新建收藏条目
```

## 页面

`GET /` 返回仪表盘单页（`learn_signal_hub/web/static/index.html`），纯原生 JS 调用上面的 API。

## 个性化推荐（v1.3）

- `GET /api/recommend?top_n=6`：推荐包（recommendations 含中文理由、continue_learning、review_reminders、cert_progress、profile、cold_start）。
- `GET /api/profile`：画像摘要（技能掌握度、差距、状态计数）。
- `POST /api/profile`：保存画像 `{role, my_skills, target_certs}`。
- `POST /api/state`：设置条目状态 `{id 或 url, state: favorite|read|completed|skipped, value}`。
- `GET /api/state/export` / `POST /api/state/import`：状态 JSON 导出/导入（与公网页 localStorage 互通）。

## 数据质量 / 全文 / 规则 / 图谱（v1.6）

- `GET /api/items?archived=1&show_hidden=1`：默认信息流排除归档（>180 天，课程/证书豁免）与规则隐藏条目；响应 `meta` 含 `hidden_count`、`archived_count`、`pinned_ids`。每条带 `archived`、`age_days`、`hidden_by_rule`、`pinned`、`summary_status`、`full_text` 状态。
- `GET /api/items/{id}/text`：本地全文（`status: ok` 时含 `text`/`blocks`/`chars`）；未抓取返回 `status: not_fetched` + 摘录。`?fetch=1` 触发抓取提取并存入本地 SQLite（遵守 robots.txt、逐域限速）；全文只存本地，不进公网 data.json。
- `GET /api/quality`：数据质量指标（摘要覆盖/有交代覆盖、打标覆盖、过期/归档/无日期计数、课程主技能覆盖）。
- `GET /api/graph`：17 技能依赖图谱（分层布局坐标、节点市场占比/掌握度/证据/路线步骤/相关条目、边=前置关系）。
- `GET /api/rules`：规则列表（含中文描述）+ 试运行结果（每条命中数、总隐藏/置顶数）。`POST /api/rules` `{rules: [...]}`：校验后原子保存到 rules.json 并返回试运行结果。规则：`{id, name, enabled, match: {keyword, source, channel, skill, platform}, action: hide|pin|tag|mute-source, tag}`；优先级 mute-source > hide > pin > tag；隐藏条目同时退出简报/推荐/路线（已学完的仍计进度）。
