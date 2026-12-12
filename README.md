# LearningRouter · 个人学习聚合平台

> **一句话简介**：个人学习聚合平台：聚合 GitHub / RSS / arXiv 等各处学习信息，去重、打标、评分，生成每日简报、学习卡片与学习路径。
>
> 🌐 **公网页面**：https://xiyangsuna.github.io/LearningRouter/ （GitHub Pages，每小时自动更新，直接打开就能看）
>
> 📦 **仓库**：https://github.com/xiyangsuna/LearningRouter

把各个地方的学习信息聚合进来，处理成你能真正学的东西：学习卡片、每日简报、练习题、小项目想法和学习路径。

不是新闻聚合，是**学习信号聚合**。信息进来之后，要回答三个问题：这是什么、为什么值得学、我下一步能做什么。

**零安装可跑**：只用 Python 3.10+ 标准库（采集、SQLite、Web 服务、仪表盘全是标准库实现），离线样例开箱即用。

## 这是什么 / 解决什么问题

学习信息散落在 GitHub、RSS 博客、arXiv、Hacker News、V2EX、Reddit、Bilibili / YouTube 和自己的收藏夹里：每天刷很多、收藏很多，真正学进去的很少；同一个东西在不同平台重复出现；收藏夹只进不出，没有下一步动作。

LearningRouter 把这些来源统一采集进来，经过**清洗去重 → 分类打标 → 摘要提炼 → 评分排序 → 学习转化**，变成每天一份能照着学的简报：精选条目、学习卡片（要点 + 为什么值得学 + 前置知识 + 小练习）、3 个小项目想法和按难度排好的学习路径。你的收藏、已读、喜欢 / 不喜欢反馈会反哺排序，越用越懂你的兴趣。

## 核心功能

- **8 个信息源聚合**：GitHub 热门项目、RSS / 技术博客、arXiv 论文、Hacker News、V2EX、Reddit、Bilibili / YouTube 元数据、个人收藏；单源失败自动降级，不影响其他源
- **去重打标**：URL 规范化（去跟踪参数）、标题相似度去重，18 类标签（AI / Agent / RAG / Python / 前端 / 后端 / 数据 / 安全等）+ 难度分级
- **摘要提炼**：规则版默认可用；配置自己的 LLM API key 后自动升级，无 key 自动降级
- **个人化评分**：热度 + 新鲜度 + 兴趣权重 + 可运行性 + 收藏 / 反馈 / 已读信号
- **学习转化**：学习卡片、练习题、小项目想法（工具型 / 应用型 / 学习型）、学习路径
- **三种用法**：CLI、本地 Web 仪表盘 + JSON API、公网静态页面（GitHub Pages，每小时自动更新）
- **进得来出得去**：OPML 订阅导入/导出、浏览器/Pocket 书签 HTML 导入、CSV/书签 HTML 导出，不锁数据
- **个人数据不出本机**：收藏、笔记、反馈存本地 SQLite；公网页面只含公开聚合条目，访客收藏 / 已读存在自己浏览器里

## 适合谁用

- 想把「刷信息」变成「学东西」的自学者，尤其是关注 AI / Agent / 编程方向的人
- 收藏夹堆积、想让收藏自动变成学习计划的人
- 想学习 Python 标准库全栈（采集、SQLite、HTTP 服务、静态站点生成）的人：整个项目零第三方依赖，代码可直接读

不适合：需要多用户账号、团队协作或公网部署完整版的场景（Web 服务是本地单用户开发服务器，无登录鉴权；公网只有只读静态版）。

## 快速开始

```bash
git clone https://github.com/xiyangsuna/LearningRouter.git
cd LearningRouter

# 0. 一条命令离线演示（样例入库 + 简报，幂等可反复跑）；doctor 自检环境
python3 -m learn_signal_hub.cli demo
python3 -m learn_signal_hub.cli doctor

# 1. 采集离线样例并入库（全部 8 个信息源）
python3 -m learn_signal_hub.cli collect --sample

# 2. 生成每日学习简报
python3 -m learn_signal_hub.cli brief

# 3. 启动本地 Web 仪表盘，浏览器打开 http://127.0.0.1:8000/
python3 -m learn_signal_hub.cli serve --port 8000

# 联网采集真实数据（各源失败会自动降级为样例）
python3 -m learn_signal_hub.cli collect
```

## 信息源（所有地方）

| 来源 | 采集方式 | 状态 |
|---|---|---|
| GitHub 热门项目 | GitHub 官方 Search API | ✅ 已实现 |
| RSS / 技术博客 | RSS / Atom 标准订阅（配置 feeds） | ✅ 已实现 |
| arXiv 论文 | arXiv 官方 API（Atom） | ✅ 已实现 |
| Hacker News | Algolia HN Search API | ✅ 已实现 |
| V2EX | 官方公开 API（热门主题） | ✅ 已实现 |
| Reddit | 公开 JSON / RSS 接口 | ✅ 已实现（可能被限流，自动降级） |
| Bilibili / YouTube | 只取元数据 + 字幕摘要入口，不搬运原视频 | ✅ 已实现（YouTube 需自己的 API key） |
| 个人收藏 | 手动添加链接、JSON/CSV/文本导入 | ✅ 已实现 |
| 官方文档 / 课程 / awesome 列表 | 通过 RSS 或个人收藏接入 | ✅ 已实现 |

采集原则：优先官方 API 和 RSS，遵守来源的服务条款，低频抓取，不做违规爬取；单个信息源失败不影响其他源，联网失败自动回退离线样例。

## 聚合处理流水线

1. **采集**：8 个信息源统一成 `LearningItem`
2. **清洗去重**：URL 规范化、内容哈希、标题相似度，同一个东西不重复推；入库去重不覆盖你的收藏/已读/笔记
3. **分类打标**：AI / Agent / RAG / Python / 前端 / 后端 / 数据 / 安全等 18 类标签 + 难度分级（入门/进阶/高级）
4. **摘要提炼**：一句话、3 个要点、为什么值得学、前置知识。规则版默认可用；配置 LLM 环境变量后自动升级，无 key 自动降级
5. **评分排序**：热度 + 新鲜度 + 兴趣权重 + 可运行性 + 个人化（收藏/喜欢加分、不喜欢减分、已读降权、与你收藏标签相似加分）
6. **学习转化**：学习卡片、练习题、小项目想法（工具型/应用型/学习型）、按难度排序的学习路径
7. **个人化**：收藏、已读、笔记、喜欢/不喜欢反馈，全部存 SQLite 并反哺排序

## CLI 使用

```bash
python3 -m learn_signal_hub.cli collect --sample          # 离线样例采集入库
python3 -m learn_signal_hub.cli collect --source arxiv    # 只采某个源（可重复）
python3 -m learn_signal_hub.cli brief --output output/brief.md
python3 -m learn_signal_hub.cli add https://example.com/a --title "好文章" --tags AI,Python
python3 -m learn_signal_hub.cli import favorites.json     # 导入收藏 JSON/CSV/URL 列表/浏览器书签 HTML
python3 -m learn_signal_hub.cli import-opml subs.opml     # 导入 RSS 订阅（FreshRSS/Miniflux/Feedly 导出的 OPML，--dry-run 预览）
python3 -m learn_signal_hub.cli export-opml --output subs.opml  # 导出订阅，可迁移到其他阅读器
python3 -m learn_signal_hub.cli list --tag AI --favorite  # 列表/过滤
python3 -m learn_signal_hub.cli search Agent              # 搜索
python3 -m learn_signal_hub.cli path --topic AI           # 学习路径
python3 -m learn_signal_hub.cli export --format md --output output/export.md  # 另支持 json/csv/html(书签)
python3 -m learn_signal_hub.cli demo                      # 一条命令离线演示
python3 -m learn_signal_hub.cli doctor                    # 自检环境/配置/数据库
python3 -m learn_signal_hub.cli serve --port 8000         # Web 仪表盘 + API
python3 -m learn_signal_hub.cli build-site                # 生成公网静态站点（docs/）
```

全局参数：`--config config.json` 指定配置，`--db data/learning_router.db` 指定数据库。

每个采集器也能单独运行，例如：

```bash
python3 -m learn_signal_hub.collectors.arxiv --sample
python3 -m learn_signal_hub.collectors.hackernews --query "AI agent"
python3 -m learn_signal_hub.collectors.favorites add https://example.com/a --title "收藏"
```

## Web 仪表盘与 API

`serve` 启动后打开 http://127.0.0.1:8000/ ：搜索、标签过滤、来源过滤、只看收藏、卡片列表、收藏/已读/喜欢/不喜欢/笔记操作、每日简报视图、学习路径视图。

JSON API（详见 [docs/api.md](docs/api.md)）：

```text
GET  /api/items?search=&tag=&source=&favorite=1
GET  /api/items/<id>                 详情 + 学习卡片 + 笔记
POST /api/items/<id>/favorite|read|feedback|notes
GET  /api/brief  /api/stats  /api/tags  /api/path?topic=AI
POST /api/collect  /api/add
```

这是本地开发服务器，只绑本机使用，不要直接暴露到公网。想要 FastAPI 版本可 `pip install -e ".[web]"` 后自行封装同一套 `storage`/`pipeline` 接口。

## 公网页面（GitHub Pages）

公网直接打开：**https://xiyangsuna.github.io/LearningRouter/**

这是纯静态公开版（`docs/index.html` + `docs/data.json`，GitHub Pages 从 main 分支 `/docs` 目录发布）：学习条目卡片、搜索、标签/来源过滤、评分/时间排序、每日简报、学习路径，手机也能看。收藏/已读状态保存在访客自己浏览器的 localStorage，不上传；公网数据只含公开聚合条目和简报，不含个人收藏、笔记等私人数据。

**自动更新**：GitHub Actions 工作流 [`.github/workflows/update-site.yml`](.github/workflows/update-site.yml) **每小时**自动采集各信息源、刷新 `docs/data.json` 并提交回 GitHub，GitHub Pages 随之自动重新发布，公网页面就是最新的。单源采集失败会自动降级，不会让整个更新失败；自动提交带 `[skip ci]` 且 push 触发排除了生成文件，不会无限循环。

- 手动立即更新：GitHub 仓库 → Actions → 「更新公网学习聚合页面」→ Run workflow。
- 本地立即刷新：`python3 -m learn_signal_hub.cli build-site`（联网采集；`--sample` 离线样例，`--from-db` 用本地数据库公开条目），然后把 `docs/` 的变化提交推送，Pages 会自动重新发布。

公网版与本地版区别：公网版是只读展示 + 浏览器本地收藏/已读；完整版（采集入库、SQLite、个人化排序、笔记/反馈、API）在本地运行，见上方快速开始。

## 配置

复制 `config.example.json` 为 `config.json` 后修改（详见 [docs/configuration.md](docs/configuration.md)）：

- `interests`：兴趣标签及权重（0–1），权重越高排序越靠前
- `sources`：每个信息源的开关和参数（GitHub 关键词、RSS feeds、arXiv 查询、Reddit 版块等），`enabled: false` 关掉某个源
- `database` / `brief.top_n`：数据库路径、简报条数

密钥只放环境变量，不要写进代码或配置文件：

```bash
export LEARNING_ROUTER_LLM_API_KEY="你的 LLM key"   # 可选，摘要升级；或 OPENAI_API_KEY
export LEARNING_ROUTER_LLM_BASE_URL="https://api.openai.com/v1"  # 可选，兼容 OpenAI 接口
export LEARNING_ROUTER_LLM_MODEL="gpt-4o-mini"      # 可选
export YOUTUBE_API_KEY="你的 YouTube Data API key"  # 可选，YouTube 元数据采集
```

没有这些 key 也能完整运行：摘要用规则版，YouTube 用离线样例。变量清单见 [.env.example](.env.example)。

## Docker 一键部署（本地）

```bash
docker compose up --build   # 打开 http://127.0.0.1:8000/，数据持久化在 ./data/
```

只绑本机端口：Web 服务无登录鉴权，不要暴露公网。

## 目录结构

```text
learn_signal_hub/
  models.py               # LearningItem 数据模型、URL 规范化、内容哈希
  http_client.py          # 统一联网请求：超时、有限重试、响应大小上限、协议校验
  config.py               # 信息源 + 兴趣权重配置加载
  storage.py              # SQLite：条目/收藏/已读/笔记/反馈/个人化权重
  cli.py                  # 统一 CLI
  collectors/             # 8 个采集器 + 注册表 collect_all()
    github_trending.py  rss_aggregator.py  arxiv.py  hackernews.py
    v2ex.py  reddit.py  video.py  favorites.py
  pipeline/
    scoring.py            # 评分排序（含个人化）
    summarize.py          # 摘要提炼（规则版 + 可选 LLM）
    learning.py           # 学习卡片/练习题/项目想法/学习路径
    daily_brief.py        # 每日简报生成
  site.py                 # 公网静态站点生成器（docs/data.json + index.html）
  web/
    server.py             # 标准库 Web 服务 + JSON API
    static/index.html     # 本地仪表盘页面
    public.html           # 公网公开版页面模板
sample_data/              # 每个信息源的离线样例
tests/                    # 50 个测试（采集/存储/流水线/CLI/Web/公网站点/安全健壮性）
docs/                     # 公网站点（index.html/data.json）+ 架构、使用、配置、API 文档
.github/workflows/        # 每小时自动采集更新公网页面
config.example.json       # 配置示例
```

## 测试

```bash
for f in tests/test_*.py; do python3 "$f"; done   # 无 pytest 也能跑
python3 -m pytest -q                               # 有 pytest 时
```

## 文档

- [架构说明](docs/architecture.md)
- [使用指南](docs/usage.md)
- [配置说明](docs/configuration.md)
- [API 说明](docs/api.md)
- [每日计划与完成记录](docs/day1-plan.md)

## 限制说明

- LLM 摘要需要你自己的 API key（环境变量配置），无 key 时用规则摘要。
- YouTube 元数据采集需要你自己的 YouTube Data API key，无 key 时用离线样例；平台不下载、不搬运原视频，字幕摘要只处理你合法取得的字幕文本。
- Reddit 公开接口可能对未认证请求限流/403，失败时自动降级样例；长期使用建议申请 Reddit API 应用走 OAuth。
- Web 服务是本地单用户开发服务器，无登录鉴权，不要暴露公网。

## 路线图

详见 [ROADMAP.md](ROADMAP.md)：全文抓取与离线阅读、移动端同步 API、规则过滤、间隔重复复习、去重质量与采集健康度。公网版继续保持只读静态 + 每小时自动更新。

## 贡献与许可证

见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [CHANGELOG.md](CHANGELOG.md)。MIT 许可证，见 [LICENSE](LICENSE)。
