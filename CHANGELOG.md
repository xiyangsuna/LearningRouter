# 更新日志

格式参考 Keep a Changelog，版本号遵循语义化版本。

## [Unreleased]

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
