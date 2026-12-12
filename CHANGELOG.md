# 更新日志

格式参考 Keep a Changelog，版本号遵循语义化版本。

## [Unreleased]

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
