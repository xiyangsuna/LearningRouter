# 更新日志

格式参考 Keep a Changelog，版本号遵循语义化版本。

## [Unreleased]

## [1.3.0] - 2026-12-12

### 新增（根据学习情况的个性化推荐）
- 学习状态模型：条目新增 `completed`（学完了）/`skipped`（不感兴趣）及四种状态时间戳，旧库自动迁移并回填；新增 `user_profile` 表（目标岗位/已掌握技能/目标证书）。仪表盘 API、CLI（`state mark/list/export/import`）、公网页 localStorage 三端状态互通（JSON 导出/导入）。
- 技能掌握度推断（0–1）：学完课程强证据、已读弱证据、收藏只算兴趣、声明技能作起点，90 天半衰期衰减；四档分级（未接触/入门/进阶/熟练），学完入门课解锁进阶难度推荐。
- 推荐引擎（`pipeline/recommend.py`，算法说明 `docs/recommendation.md`）：gap_fit/next_step_fit/interest_fit/path_fit/cert_fit/freshness/popularity 七分量加权，跳过相似降权、太易/太难惩罚、同源多样性重排，已读/学完/跳过/失效排除；每条推荐带中文理由；无状态时冷启动并标注。公网页 JS 同算法实现，parity 测试保证同序。
- 表面：公网页与仪表盘新增「为你推荐」（Top 6 + 理由 + 信号条）、「继续学习」、学习画像卡（掌握度条 + 差距）、首次引导选择面板、课程「学完了」与「不感兴趣」操作、证书目标切换与备考进度（如「AI-103 备考进度 2/4」）；每日简报新增「今日为你推荐」与「复习提醒」；CLI 新增 `recommend [--explain]`、`profile show/init`；API 新增 `/api/recommend`、`/api/profile`、`/api/state`、`/api/state/export|import`；`data.json` 新增 `profile_defaults` 与 `recommendation_config`。
- 测试新增 `tests/test_recommend.py`（21 项：掌握度推断/衰减/分档、next-step 难度、各 fit 分量、跳过惩罚、多样性、冷启动、理由生成、旧库迁移、JS/Python parity、API、简报）。


## [1.2.0] - 2026-12-12

### 新增（全平台扩展 Phase B + 前端重设计）
- 前端全面重设计（设计记录 `docs/design-frontend.md`，前后对比截图 `docs/screenshots/`）：公网页与仪表盘改为「频道开关台 + 岗位技能雷达信号条 + 密集信号流」布局；IBM Plex Sans + JetBrains Mono 数据字体；深色模式（切换持久化、跟随系统）；键盘导航（频道方向键、`/` 聚焦搜索）；骨架屏/空状态/错误重试/toast；移动端 390px 验证。
- 课程增量发现：DeepLearning.AI 官方 sitemap（/courses/ + /specializations/）与 Google Skills 公开目录子源，外部课程从 34 增至 97 门（联网实测：DLAI 42、Google Skills 16、MS Learn 27、种子 25 去重后 97）。
- 链接存活检查（`liveness.py`）：HEAD/Range 顺序限量检查；课程/证书带存活状态（存活/失效/未知 + 检查时间），失效课程自动退出学习路径；`check-links` 命令；`cert-check` 命令复核 26 张证书官方链接并生成 `docs/cert-liveness-report.md`。
- 证书↔课程备考映射：26 张证书全部有 `prep_courses`（引用课程目录真实条目，退役证书映射替代备考）；站点证书行可展开备考课程；简报「课程与证书动态」给出备考建议；测试保证每个引用可解析。
- 模型目录：OpenRouter 公开 API（上下文/价格）与 Ollama 本地模型库（规模/拉取数）子源，站点显示价格、上下文、本地可跑徽章（联网实测 24 条）。
- 雷达修复与趋势：English/Communication 等软性要求进独立非技能桶，不再污染技能排名（修复 Phase A 的 English 噪音）；14 天趋势按岗位发布日期回填历史（`job_signals` 分桶 + `radar --trend` + 站点趋势条与近 7 天涨跌）；`my_skills` 配置与技能差距（`radar --gap`、简报差距小节、学习路径差距加权）。
- 测试从 69 增至 87（新增 `tests/test_phase_b.py` 18 个：sitemap/目录/OpenRouter/Ollama 解析、存活标记、证书报告、备考映射完整性、非技能桶、趋势与差距计算、失效课程退出路径、站点新字段）。

## [1.1.0] - 2026-12-12

### 新增（全平台扩展 Phase A，设计见 docs/design-all-platform.md）
- 八类信息体系：资讯/论文/项目/课程/证书/岗位/工具模型/视频；条目新增 `item_type`、`platform`、`skills`、`job_skills` 字段，旧数据库自动迁移（加列守卫 + 旧行推导兜底），旧数据兼容。
- 7 个新采集通道：Hugging Face（Daily Papers + 趋势模型）、MCP 官方注册表、Product Hunt、课程目录（Microsoft Learn 官方 API + 15 条精选种子）、岗位信号（HN Who is Hiring / Remote OK / Arbeitnow）、证书目录（26 张，含 MLS-C01/AI-102/TF 退役标注与替代）、GitHub Releases（12 仓库 Atom）；RSS 默认订阅包扩到 16 个官方源（含 Anthropic sitemap 适配）；YouTube 频道 RSS 免 key（9 频道）。
- 岗位技能雷达：岗位技能抽取与聚合（`skills.py`），CLI `radar` 子命令、`GET /api/radar`、简报「岗位技能雷达」小节、公网与仪表盘雷达视图；collect 入库时写入 `job_signals` 与 `source_health` 表。
- 每日简报分频道：今日资讯/论文/项目/工具与模型/视频/岗位技能雷达/课程与证书动态；学习卡片与学习路径只排可学条目（岗位/证书不进学习步骤）。
- 评分升级：类型修正（工具/课程/在考证书加分、退役证书降权、岗位按技能交集加分）；课程/证书新鲜度长效衰减。
- 界面频道化：公网页面八类频道 chips + 平台过滤 + 证书目录表 + 课程频道 + 来源健康面板；本地仪表盘频道过滤 + 雷达/健康视图；`/api/items` 支持 `item_type`/`platform` 过滤，新增 `/api/sources`。
- `doctor` 增加信息源通道清单与逐源健康报告；`config.example.json` 同步 16 源 RSS 包与全部新通道开关。
- 测试从 50 增至 69（新增 tests/test_all_platform.py 19 个：各新采集器解析、岗位技能抽取词边界、证书目录完整性与退役标记、简报频道、退役证书评分、旧库迁移、站点频道数据）。

### 新增
- `demo` 一条命令离线演示、`doctor` 自检（环境/配置/数据库/样例/公网数据/可选密钥）。
- OPML 订阅导入/导出（`import-opml` / `export-opml`，含 `--dry-run`），可与 FreshRSS/Miniflux/Feedly 互迁。
- 浏览器/Pocket 书签 HTML 导入（`import bookmarks.html`）；导出新增 CSV 与书签 HTML 格式。
- `LICENSE`（MIT，与 pyproject 一致）、`.env.example`、`CONTRIBUTING.md`、`ROADMAP.md`、CI 测试工作流、Docker 一键部署（Dockerfile + docker-compose.yml）、`examples/` 导入示例。

### 修复
- CLI 显式 `--config` 指向不存在/损坏文件时不再静默忽略或抛 traceback，改为人话报错并以退出码 2 结束。
- `import` 文件不存在/导入 0 条时给出可操作提示；`--limit`/`--top-n` 校验为正整数。

## [1.0.1] - 2026-12-12
- 8 个信息源聚合、去重打标、规则/LLM 摘要、个人化评分、学习卡片/路径、CLI + 本地 Web 仪表盘 + GitHub Pages 公网版（每小时自动更新）。
