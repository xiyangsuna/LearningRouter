# 更新日志

格式参考 Keep a Changelog，版本号遵循语义化版本。

## [Unreleased]

## [1.5.0] - 2026-12-13

### 新增（信号深化 + 学习闭环，Phase C）
- 国内岗位信号：新增 V2EX 酷工作公开 API 采集（`v2ex.com/api/topics/show.json?node_name=jobs`），只保留有招聘证据的帖子（讨论帖/「不是招聘」过滤、联系方式脱敏），抽取技能/薪资/地点并标记 `region=domestic`；掘金招聘 RSS/搜索与 OSChina 岗位 RSS 经实测不可公开获取，结论记录在 `DOMESTIC_SOURCE_NOTES`。岗位雷达支持全部/国内/海外切换（站点分段开关、CLI `radar --region`、API `?region=`），`job_signals` 按地区存储（旧信号迁移为海外），路线市场热度默认用合并值并标注国内占比。
- 课程主技能验证与缺口补齐：课程按标题×3+元数据×2+摘要×1 的证据规则定主技能（平局看标题证据位置，具体技能胜过 AI/LLM 伞形技能，JavaScript 不误判 Java），写入 `primary_skill`/证据/置信度；路线课程步必须主技能匹配（Kubernetes 教程归 DevOps，不再冒充 Backend 步）。定向发现：MS Learn 全量模块按主技能筛选、DeepLearning.AI sitemap 按主技能挑课、Google Skills 按技能关键词定向查；新增 Security/MCP/Eval/Math/Frontend/Mobile/Backend/Data/RAG/Python 缺口种子课。`course_skill_coverage` 报告每技能存活主课程数。
- SRS 复习闭环：学完自动进入 1/3/7/14/30 天间隔重复；简报「今日复习 N 条」、站点/仪表盘复习面板（记得→下一档、忘了→回 1 天并记遗忘）、CLI `review [--due|--all] / review mark`、API `/api/review`；复习结果进入掌握度推断（记得刷新证据、忘了衰减 ×0.55）；公网页 localStorage 同阶梯，状态导出/导入含复习与自评。
- 跨平台同一事件聚合：标题 SimHash + 实体键（模型/repo/版本）聚类同一事件（HF 模型 + GitHub Release + 新闻合并为一张卡），不同实体/不同版本绝不合并（误合并防线有测试）；站点信息流显示「同一事件 · N 个来源」可展开，简报按事件计数，`data.json` 输出 `events` 与去重指标。
- 证书推荐与周报：证书按岗位匹配 0.30 + 差距覆盖 0.30 + 备考可行性 0.20（存活备考课数/预计学时）+ 市场热度 0.12 + 级别契合 0.08 排序，退役证书排除并给替代加分；站点「推荐考取」Top 3、CLI `certs --recommend`、API `/api/certs/recommend`。周报（CLI `weekly`、简报小节、站点面板、API `/api/weekly`）：本周学完、路线推进、雷达涨跌、新差距、复习到期、下周计划，空周如实说明。
- 技能自评校准：每技能可自评不会/了解/熟练（站点下拉、CLI `profile rate`、API 画像），自评给掌握度封顶/托底并显示来源（如「自评熟练 · 行为证据进阶」「自评熟练 · 行为证据未接触（待验证）」）；推荐与路线使用校准后档位。
- 来源健康历史：每日持久化每源条数/成功/延迟，站点健康面板 14 天成功柱 + 7 天成功率，doctor 显示成功率/连续失败/延迟，简报对连续失败 ≥2 天的源告警（如「Reddit 已连续失败 N 天」）。
- 测试新增 `tests/test_phase_c.py`（20 项：V2EX 解析/过滤/脱敏、去重偏好、雷达地区拆分与迁移、主技能回归、定向发现、路线主技能步、SRS 阶梯与掌握度效应、事件合并与误合并防线、证书推荐、周报、自评校准、健康历史、站点字段、API、CLI、JS parity）。总测试 124 → 144。


## [1.4.0] - 2026-12-12

### 新增（完整推荐路线）
- 路线引擎（`pipeline/route.py`，算法说明 `docs/recommendation.md` 路线章节）：技能依赖图（17 技能、前置边人工策展、环检测测试守卫）；目标技能 = 岗位必需 ∪ 目标证书技能 ∪ 雷达 Top5 高差距技能（占比 ≥15%、急跌技能除外），补齐全部前置；拓扑排序（前置优先，同层按市场热度占比/Δ7）。岗位映射新增 Java后端、AI产品经理。
- 五阶段路线：基础补齐 → 核心技能 → 项目实战 → 证书备考 → 面试冲刺（空阶段不显示）。每步含存活课程（按档位+1 难度、学完课程计入进度）、项目、深化材料（论文/视频优先），带预计学时（真实时长优先，默认课程 4h/视频 0.5h/论文 1h/项目 6h）、市场热度（占比 + Δ7）、中文理由（补差距/前置/备考/市场热度）。完整版与快速版（只排高差距与证书技能、每技能最短存活课程）两版本。
- 自适应重排：学完一步后掌握度上升，后续步骤按新档位重排（太易步骤被下一档替代）；跳过一步自动换同技能同难度替代；雷达刷新带入的新技能标「新增」；退役目标证书自动改按替代证书备考并说明。
- 周计划：`route.hours_per_week`（默认 5）把剩余步骤排进第 1/2/3…周（含跨周续行周），给出预计完成日期；简报新增「学习路线进度」小节（当前阶段、完成率、下 3 步、本周路线）。
- 表面：公网页新增「完整路线」视图（与信号流切换、纵向时间线、阶段进度、当前步高亮、市场热度 chip、完整/快速切换、每周小时选择、每步学完了/跳过自动换步）；仪表盘「学习路径」视图升级为完整路线（`/api/route`）；CLI 新增 `route [--variant full|fast] [--hours N] [--explain] [--json]`；`data.json` 新增 `route_defaults`（岗位技能/依赖图/学时默认值）与 `route_schema`（v2，`path` 简版字段保留兼容）。公网页 JS 路线核心与 Python 对齐，parity 测试保证同输入同序 step ids。
- 测试新增 `tests/test_route.py`（16 项：依赖图有效性、拓扑序、阶段分配、存活课程与难度递进、快速/完整差异、进度、学完重排、跳过替代、周计划数学、市场热度、冷启动、新增标记、退役证书替代、API/简报、JS parity、站点字段）。总测试 108 → 124。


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
