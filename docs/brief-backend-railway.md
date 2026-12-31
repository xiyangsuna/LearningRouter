# 简报后端（Railway）部署说明

架构：每日简报存后端 SQLite 的 `briefs` 表，公网网站（GitHub Pages）
通过只读接口读取，不再把简报存进 GitHub 仓库文件。

## 接口

- `GET /api/health` — 健康检查（含 `public_mode` 与简报条数）
- `GET /api/briefs?limit=30` — 最近简报列表（不含全文）
- `GET /api/briefs/<YYYY-MM-DD>` — 某天简报（全文 + top + 岗位雷达）；
  日期不存在返回 200 空状态 `{brief: null, message, available}`，不抛 500

跨域：仅允许 `https://xiyangsuna.github.io` 读取 `/api/briefs*`（CORS 白名单）。

## 安全边界（公网模式）

环境变量 `LEARNING_ROUTER_PUBLIC_MODE=1` 开启后，服务只开放上面三个
只读接口；收藏、笔记、画像、采集等全部个人接口与所有 POST 一律返回
403。**不要**在没有这个开关的情况下把本地服务暴露到公网。

## 环境变量（Railway 服务里设置）

| 变量 | 值 | 说明 |
| --- | --- | --- |
| `LEARNING_ROUTER_PUBLIC_MODE` | `1` | 公网模式开关（Dockerfile.railway 已内置） |
| `LEARNING_ROUTER_DB` | `/app/data/learning_router.db` | 数据库路径（已内置，可覆盖） |
| `PORT` | 平台注入 | 监听端口，代码已优先读 `$PORT` |

## 上线步骤（需要账号本人在 Railway 网页端做）

1. Railway 新建项目 → Deploy from GitHub repo → 选 `xiyangsuna/LearningRouter`，
   分支选本功能合并后的 `main`（或先选功能分支验证）。
2. 服务设置里确认构建用 `Dockerfile.railway`（仓库根 `railway.json` 已指定），
   健康检查路径 `/api/health`。
3. **持久化**：Railway 容器文件系统默认不持久，重启会丢数据库。
   给服务挂一个 Volume 到 `/app/data`，否则简报历史会在重启后清空，
   需要重新跑种子导入（见下）。
4. 部署成功拿到 `https://<服务>.up.railway.app` 域名后，把
   `learn_signal_hub/web/public.html` 里的 `BRIEF_API_BASE` 常量改成该域名，
   重新 build-site 并推送，GitHub Pages 的简报区即改为调接口读；
   接口不可用时页面自动回退到 data.json 的当天简报并友好提示。

## 简报入库（日常链路）

- 生成并入库：`python3 -m learn_signal_hub.cli brief-save`
  （从数据库条目构建当天简报，日期按 Asia/Shanghai）
- 从已有站点数据导入：`python3 -m learn_signal_hub.cli brief-save --data-json docs/data.json`
- 历史种子导入：`python3 scripts/import_brief_seeds.py --db <db路径> --briefs-dir <每日任务简报目录>`
