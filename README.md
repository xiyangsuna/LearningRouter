# LearningRouter · 个人学习聚合平台

> **一句话简介**：全平台学习信息中枢：聚合资讯、论文、项目、课程、证书、岗位信号、工具/模型、视频八类学习信息，去重、打标、评分，生成每日简报、学习卡片、学习路径与岗位技能雷达。
>
> 🌐 **公网页面**：https://xiyangsuna.github.io/LearningRouter/ （GitHub Pages，每小时自动更新，直接打开就能看）
>
> 📦 **仓库**：https://github.com/xiyangsuna/LearningRouter

把各个平台的学习信息聚合进来，处理成你能真正学的东西：学习卡片、每日简报、练习题、小项目想法和学习路径。

不是新闻聚合，是**学习信号聚合**。信息进来之后，要回答三个问题：这是什么、为什么值得学、我下一步能做什么。全平台扩展设计见 [docs/design-all-platform.md](docs/design-all-platform.md)。

**零安装可跑**：只用 Python 3.10+ 标准库（采集、SQLite、Web 服务、仪表盘全是标准库实现），离线样例开箱即用。

## 这是什么 / 解决什么问题

学习信息散落在 GitHub、RSS 博客、arXiv、Hacker News、V2EX、Reddit、Bilibili / YouTube 和自己的收藏夹里：每天刷很多、收藏很多，真正学进去的很少；同一个东西在不同平台重复出现；收藏夹只进不出，没有下一步动作。

LearningRouter 把这些来源统一采集进来，经过**清洗去重 → 分类打标 → 摘要提炼 → 评分排序 → 学习转化**，变成每天一份能照着学的简报：精选条目、学习卡片（要点 + 为什么值得学 + 前置知识 + 小练习）、3 个小项目想法和按难度排好的学习路径。你的收藏、已读、喜欢 / 不喜欢反馈会反哺排序，越用越懂你的兴趣。

## 核心功能

- **全平台八类聚合（16 个采集通道）**：资讯（官方博客 RSS 包、HN、V2EX、Reddit、Product Hunt）、论文（arXiv、HF Daily Papers）、项目（GitHub 热门、关键仓库 Releases）、课程（Microsoft Learn 目录 API + DeepLearning.AI sitemap 增量发现 + Google Skills 目录 + 精选种子，97+ 门外部课，带链接存活状态）、证书（26 张主流 AI/云/Java 认证目录，含退役避坑标注）、岗位信号（HN Who is Hiring、Remote OK、Arbeitnow）、工具/模型（HF 趋势模型、MCP 官方注册表、Product Hunt、OpenRouter 模型目录含价格/上下文、Ollama 本地模型库含规模/拉取数）、视频（YouTube 频道 RSS 免 key、Bilibili 元数据）；单源失败自动降级，不影响其他源
- **岗位技能雷达 + 趋势 + 技能差距 + 国内/海外拆分**：从岗位信号抽取技能需求计数（Agent/RAG/Java/FDE/评测…；English 等软性要求进独立非技能桶，不污染排名），14 天趋势与近 7 天涨跌（按岗位发布日期回填历史，不编造）；国内信号来自 V2EX 酷工作公开帖，海外来自 HN/RemoteOK/Arbeitnow，可按全部/国内/海外切换（`radar --region`），配置 `my_skills` 后自动算「我的技能差距」并给学习路径加权，简报、仪表盘、公网页面均有
- **去重打标**：URL 规范化（去跟踪参数）、标题相似度去重，技能词典对齐求职方向（AI / Agent / RAG / Prompt / MCP / Eval / Java / FDE / Python / 前端 / 后端 / 数据 / 安全等）+ 难度分级；每条带平台与八类类型（`item_type`/`platform`/`skills`/`job_skills`）
- **频道化界面（v1.2 重设计）**：左侧频道开关台（八类频道 + 实时计数 + 来源健康点）+ 岗位技能雷达信号条（14 天趋势 + 差距高亮）+ 密集信号流（信号格评分、为什么值得学、收藏/已读）；证书表带链接存活状态与备考课程展开，课程带存活/失效徽章，模型带价格/上下文/本地可跑徽章；深色模式（可切换、跟随系统）、键盘导航（方向键切频道、`/` 聚焦搜索）、移动端自适应。设计记录见 [docs/design-frontend.md](docs/design-frontend.md)
- **摘要提炼**：规则版默认可用；配置自己的 LLM API key 后自动升级，无 key 自动降级
- **个人化评分**：热度 + 新鲜度（课程/证书长效衰减）+ 兴趣权重 + 可运行性 + 类型修正（在考证书/工具/课程加分、退役证书降权、岗位按技能交集加分）+ 收藏 / 反馈 / 已读信号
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

# 1. 采集离线样例并入库（全部 15 个采集通道，八类信息）
python3 -m learn_signal_hub.cli collect --sample

# 2. 生成每日学习简报
python3 -m learn_signal_hub.cli brief

# 3. 启动本地 Web 仪表盘，浏览器打开 http://127.0.0.1:8000/
python3 -m learn_signal_hub.cli serve --port 8000

# 联网采集真实数据（各源失败会自动降级为样例）
python3 -m learn_signal_hub.cli collect
```

## 信息源（全平台来源矩阵）

| 类型 | 来源 | 采集方式 | 状态 |
|---|---|---|---|
| 资讯 | 官方博客 RSS 包（OpenAI/DeepMind/Google AI/Microsoft Research/Azure/LangChain/HF/Meta/Spring/K8s/GitHub Changelog/量子位/InfoQ 中文/掘金/少数派/Product Hunt，Anthropic 用 sitemap） | RSS/Atom/sitemap（配置 feeds，可增删） | ✅ 已实现（2026-12-12 逐个联网验证可解析） |
| 资讯 | Hacker News | Algolia HN Search API | ✅ 已实现 |
| 资讯 | V2EX | 官方公开 API（热门主题） | ✅ 已实现 |
| 资讯 | Reddit | 公开 JSON 接口 | ✅ 已实现（常被 403/限流，自动降级样例并标注） |
| 论文 | arXiv | arXiv 官方 API（Atom） | ✅ 已实现 |
| 论文 | Hugging Face Daily Papers | HF 官方 API | ✅ 已实现 |
| 项目 | GitHub 热门项目 | GitHub 官方 Search API（无鉴权 10 次/分钟） | ✅ 已实现 |
| 项目 | GitHub Releases（LangGraph/Spring AI/Ollama 等 12 仓库） | 官方 Atom feeds | ✅ 已实现 |
| 课程 | Microsoft Learn | 官方目录 API（模块/时长/级别） | ✅ 已实现 |
| 课程 | DeepLearning.AI | 官方 sitemap 增量发现（/courses/、/specializations/，按 lastmod） | ✅ 已实现（2026-12-12 联网验证，单轮 42 门） |
| 课程 | Google Skills | 公开目录页内嵌 JSON（关键词检索 AI 相关课） | ✅ 已实现（2026-12-12 联网验证，单轮 16 门） |
| 课程 | AWS Skill Builder / Coursera / edX / Kubernetes / Databricks / Oracle / 腾讯云 / 阿里云等 | 人工精选种子（明确标注 curated，链接以平台为准） | ✅ 已实现（种子 25 条，兼作证书备考池） |
| 课程 | 链接存活检查 | HEAD/Range 顺序检查（限量、带延迟），失效自动标记并退出学习路径 | ✅ 已实现（`check-links` 命令，站点显示存活/失效） |
| 证书 | AWS/Azure/Google/阿里云/华为/腾讯云/Oracle/Databricks/Snowflake/NVIDIA/软考等 26 张 | 结构化目录（颁发机构/级别/有效期/技能/官方链接/退役状态/备考课程映射） | ✅ 已实现（含 3 张退役避坑：MLS-C01、AI-102、TF 证书；`cert-check` 链接复核报告见 docs/cert-liveness-report.md） |
| 岗位 | V2EX 酷工作（国内）+ HN Who is Hiring / Remote OK / Arbeitnow（海外） | 公开 API，抽取技能需求；V2EX 只收招聘帖并脱敏联系方式 | ✅ 已实现（→ 岗位技能雷达，含国内/海外拆分） |
| 工具/模型 | Hugging Face 趋势模型 | HF 官方 API（点赞/下载/趋势分） | ✅ 已实现 |
| 工具/模型 | MCP 官方注册表 | registry.modelcontextprotocol.io API | ✅ 已实现 |
| 工具/模型 | Product Hunt | 官方公开 Feed | ✅ 已实现 |
| 工具/模型 | OpenRouter 模型目录 | 官方公开 API（上下文长度、输入/输出价格） | ✅ 已实现（2026-12-12 联网验证，466 模型中取最新 12） |
| 工具/模型 | Ollama 本地模型库 | 公开库页面解析（参数规模、拉取数） | ✅ 已实现（2026-12-12 联网验证，本地可跑标记） |
| 视频 | YouTube（9 个官方/创作者频道） | 频道 RSS（免 API key） | ✅ 已实现 |
| 视频 | Bilibili / YouTube 搜索 | 只取元数据 + 字幕摘要入口，不搬运原视频 | ✅ 已实现（搜索需自己的 API key，频道 RSS 免 key） |
| 个人 | 个人收藏 | 手动添加链接、JSON/CSV/文本/OPML/书签导入 | ✅ 已实现（永不进公网数据） |

明确不做：Boss 直聘/拉勾/小红书/抖音等登录墙平台不爬取（岗位只走公开源 + 可手动导入收藏）；X 付费 API 不接；不搬运全文与原视频。设计细节与分期见 [docs/design-all-platform.md](docs/design-all-platform.md)。

采集原则：优先官方 API 和 RSS，遵守来源的服务条款，低频抓取，不做违规爬取；单个信息源失败不影响其他源，联网失败自动回退离线样例。

## 聚合处理流水线

1. **采集**：15 个通道统一成 `LearningItem`（带 `item_type` 八类、`platform`、`skills`、`job_skills`）
2. **清洗去重**：URL 规范化、内容哈希、标题相似度，同一个东西不重复推；入库去重不覆盖你的收藏/已读/笔记
3. **分类打标**：AI / Agent / RAG / Prompt / MCP / Eval / Java / FDE / Python / 前端 / 后端 / 数据 / 安全等标签 + 难度分级（入门/进阶/高级）；岗位条目额外抽取技能需求
4. **摘要提炼**：一句话、3 个要点、为什么值得学、前置知识。规则版默认可用；配置 LLM 环境变量后自动升级，无 key 自动降级
5. **评分排序**：热度 + 新鲜度 + 兴趣权重 + 可运行性 + 个人化（收藏/喜欢加分、不喜欢减分、已读降权、与你收藏标签相似加分）
6. **学习转化**：学习卡片、练习题、小项目想法（工具型/应用型/学习型）、按难度排序的学习路径
7. **个人化**：收藏、已读、笔记、喜欢/不喜欢反馈，全部存 SQLite 并反哺排序

## 个性化推荐（根据你的学习情况）

推荐不再只按市场热度：系统根据你学完/读过/收藏/跳过的内容推断每项技能的掌握度（学完课程是强证据、已读是弱证据、收藏只算兴趣，证据按 90 天半衰期衰减），再结合岗位雷达算出你的技能差距。每条候选按七个分量打分：补差距（0.30）、难度下一步（0.24，你的档位 +1）、兴趣贴合（0.16）、学习路径位置（0.12）、目标证书备考映射（0.12）、新鲜度（0.08）、热度（0.10），并对太易/太难、与你跳过的内容相似、同源扎堆做降权；已读/学完的条目不再推荐。学完一门入门课会解锁进阶难度的推荐，并更新证书备考进度（如「AI-103 备考进度 2/4」）。

```bash
python3 -m learn_signal_hub.cli profile init     # 设目标岗位 + 已掌握技能 + 目标证书
python3 -m learn_signal_hub.cli state mark <条目id或URL> completed   # 标记学完了
python3 -m learn_signal_hub.cli recommend --explain   # 看推荐及理由
```

没有学习记录时是「冷启动」模式（按岗位差距 + 热度，并明确标注）；公网页首次打开会引导你选岗位与技能，状态保存在浏览器本地，可导出 JSON 在仪表盘导入。算法细节与冷启动说明见 [`docs/recommendation.md`](docs/recommendation.md)。诚实边界：掌握度是行为推断而非测评，适合做排序信号，不适合当能力证明。

## 完整推荐路线

不只是「下一步推荐」，还有一条从你当前学习状态走到目标岗位/证书的**完整分阶段路线**：基础补齐 → 核心技能 → 项目实战 → 证书备考 → 面试冲刺。目标技能 = 岗位必需技能 + 目标证书技能 + 岗位雷达高频差距技能，再按技能依赖图补齐前置（比如学 RAG 前先补 Prompt 与 Data）；排序前置优先、同层按市场热度。每一步带预计学时、市场热度（占比 + 近 7 天涨跌）和中文理由；按每周可投入小时数排周计划并给出预计完成日期。学完或跳过一步，路线会按新掌握度自动重排（太易的步骤换下一档、跳过的自动换同技能替代）。

```bash
python3 -m learn_signal_hub.cli route                    # 完整版路线（分阶段 + 周计划）
python3 -m learn_signal_hub.cli route --variant fast --hours 8 --explain
```

公网页顶部「完整路线」视图与本地仪表盘「完整路线」视图可视化同一条路线（时间线、阶段进度、当前步、完整/快速切换、每周小时选择）；每日简报含「学习路线进度」。路线算法见 [`docs/recommendation.md`](docs/recommendation.md) 路线章节。诚实边界：预计学时是估算（课程有真实时长时用真实时长），技能依赖图是人工策展而非机器学习。

**学习闭环（v1.5）**：学完自动进入 SRS 复习（1/3/7/14/30 天，记得进档/忘了重置，复习结果回流掌握度）；技能自评（不会/了解/熟练）与行为证据融合校准并显示来源；同一事件跨平台合并展示（SimHash+实体键，不同实体/版本不合并）；证书推荐 Top 3（岗位匹配+差距覆盖+备考可行性）；学习周报（本周学完/路线推进/雷达涨跌/下周计划）；课程主技能证据化定标（路线课程步必须主技能匹配）；来源健康 14 天历史与连续失败告警。命令：`review`、`certs --recommend`、`weekly`、`profile rate`、`radar --region domestic`。

**数据质量与阅读（v1.6）**：摘要缺口自动回填（抓页面 meta 描述/正文首段，遵守 robots.txt + 逐域限速，失败记录原因不编造）；打标扩充关键词与来源/类型先验（AI 实验室博客、Product Hunt 工具、V2EX 讨论等有诚实归类，不硬塞技能），45 条打标黄金集守卫准确率；课程主技能加标题证据门槛（Security/Backend/Data 必须标题有证据才可为主技能）；过期治理：>90 天条目评分降权（×0.55），>180 天归档退出默认信息流/简报/推荐（课程/证书豁免，「含归档」开关可查）。全文阅读：本地仪表盘点「阅读全文」按需抓取正文提取存入 SQLite（保留标题/段落/列表/代码，搜索可命中正文），公网版只显示摘录 + 原文链接。规则过滤：按关键词/来源/频道/技能/平台自动隐藏、置顶、打标、整源静音（优先级 静音>隐藏>置顶>打标），信息流/简报/推荐/路线同步生效并显示「已按规则隐藏 N 条」。技能图谱：17 技能依赖分层 SVG（节点大小=市场占比、颜色=掌握度档位），点节点看证据/差距/路线步骤。命令：`quality [--fix] [--json]`、`fetch-text --item <id>|--all-missing|--summaries`、`rules list|add|remove|test|export|import`。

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
python3 -m learn_signal_hub.cli radar                     # 岗位技能雷达（--trend 14 天趋势，--gap 我的技能差距，--sample 离线样例）
python3 -m learn_signal_hub.cli check-links               # 课程/证书链接存活检查（失效自动标记）
python3 -m learn_signal_hub.cli cert-check                # 证书官方链接复核，生成 docs/cert-liveness-report.md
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

`serve` 启动后打开 http://127.0.0.1:8000/ ：八类频道过滤、搜索、标签/来源过滤、只看收藏、卡片列表、收藏/已读/喜欢/不喜欢/笔记操作、每日简报视图、学习路径视图、岗位技能雷达视图、来源健康视图。

JSON API（详见 [docs/api.md](docs/api.md)）：

```text
GET  /api/items?search=&tag=&source=&item_type=&platform=&favorite=1
GET  /api/items/<id>                 详情 + 学习卡片 + 笔记
POST /api/items/<id>/favorite|read|feedback|notes
GET  /api/brief  /api/stats  /api/tags  /api/path?topic=AI
GET  /api/radar                      岗位技能雷达（含 14 天趋势、技能差距、非技能要求）
GET  /api/sources                    来源健康（每源条数/最近成功/失败）
POST /api/collect  /api/add
```

这是本地开发服务器，只绑本机使用，不要直接暴露到公网。想要 FastAPI 版本可 `pip install -e ".[web]"` 后自行封装同一套 `storage`/`pipeline` 接口。

## 公网页面（GitHub Pages）

公网直接打开：**https://xiyangsuna.github.io/LearningRouter/**

这是纯静态公开版（`docs/index.html` + `docs/data.json`，GitHub Pages 从 main 分支 `/docs` 目录发布）：左侧频道开关台、岗位技能雷达信号条（14 天趋势 + 我的差距高亮）、密集信号流、搜索、标签/来源/平台过滤、评分/时间排序、每日简报（分频道）、证书表（存活状态 + 退役标注 + 备考课程展开）、课程频道（存活/失效徽章）、模型价格/上下文徽章、来源健康面板、学习路径、深色模式，手机也能看。收藏/已读状态保存在访客自己浏览器的 localStorage，不上传；公网数据只含公开聚合条目和简报，不含个人收藏、笔记等私人数据。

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
tests/                    # 169 个测试（采集/存储/流水线/CLI/Web/公网站点/推荐/路线/质量/规则/安全健壮性）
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
