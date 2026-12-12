# 使用指南

## 安装与启动

无需安装，Python 3.10+ 即可：

```bash
git clone https://github.com/xiyangsuna/LearningRouter.git
cd LearningRouter
python3 -m learn_signal_hub.cli demo               # 一条命令离线演示
python3 -m learn_signal_hub.cli doctor             # 自检
python3 -m learn_signal_hub.cli collect --sample   # 离线样例采集入库
python3 -m learn_signal_hub.cli serve --port 8000  # 打开 http://127.0.0.1:8000/
```

可选安装为命令：`pip install -e .` 后可用 `learning-router` 命令。

## 日常流程

1. **采集**：`collect` 联网采集全部启用信息源并入库去重；`collect --sample` 用离线样例；`collect --source arxiv --source hackernews` 只采指定源。
2. **看简报**：`brief` 输出 Markdown 每日简报（今日信号、分频道小节：今日资讯/论文/项目/工具与模型/视频、岗位技能雷达、课程与证书动态、主题分组、学习卡片、3 个小项目建议）；`brief --output output/brief.md` 写文件。
3. **看市场要什么技能**：`radar` 输出岗位技能雷达（近 30 天岗位信号的技能提及排行，`--sample` 离线样例、`--days N` 改窗口）；`radar --trend` 看 14 天趋势与近 7 天涨跌（按岗位发布日期回填，无历史的日子不补造）；在 config.json 写 `my_skills` 后 `radar --gap` 只看你的技能差距，学习路径会自动优先排差距技能；网页仪表盘与公网页面也有雷达视图。学什么先看市场要什么，再用 `path --topic <技能>` 排学习路径。课程/证书链接失效可用 `check-links` 复查（失效课程自动退出路径），证书官方链接用 `cert-check` 生成复核报告（docs/cert-liveness-report.md），站点证书表点「备考 N 门」可展开每张证书的备考课程。
4. **收藏与反馈**：网页仪表盘里点收藏/已读/👍/👎/笔记，或 CLI `add <url> --title ... --tags AI,Python`。反馈会反哺排序：喜欢的同类内容往前排，不喜欢的往后排。
5. **学习路径**：`path --topic AI` 按难度（入门→进阶→高级）生成路径；网页里点「学习路径」也可看。
6. **导出**：`export --format md|json|csv|html --output <文件>`（html 为浏览器书签格式）。
7. **订阅迁移**：`import-opml <文件>` 导入 FreshRSS/Miniflux/Feedly 导出的 OPML（`--dry-run` 预览），`export-opml` 导出当前订阅。

## 个人收藏导入

`import <文件>` 支持三种格式：

- JSON 数组：`[{"url": "...", "title": "...", "summary": "...", "tags": ["AI"], "note": "..."}]`
- CSV：表头含 `url,title,summary,tags`
- 纯文本：每行一个 URL
- 浏览器/Pocket/Karakeep 书签 HTML：`import bookmarks.html`（示例见 `examples/bookmarks.html`）

收藏同时写入 `data/favorites.json` 和数据库，并自动标为收藏。

## 单个采集器

每个采集器都能独立运行并输出 JSON，方便调试或当独立小工具用：

```bash
python3 -m learn_signal_hub.collectors.github_trending --query "ai agent"
python3 -m learn_signal_hub.collectors.huggingface --sample
python3 -m learn_signal_hub.collectors.jobs --sample
python3 -m learn_signal_hub.collectors.certs --sample
python3 -m learn_signal_hub.collectors.courses --sample
python3 -m learn_signal_hub.collectors.mcp_registry --sample
python3 -m learn_signal_hub.collectors.rss_aggregator --url https://example.com/feed.xml
python3 -m learn_signal_hub.collectors.arxiv --query "cat:cs.CL"
python3 -m learn_signal_hub.collectors.hackernews --query "LLM"
python3 -m learn_signal_hub.collectors.v2ex
python3 -m learn_signal_hub.collectors.reddit --subreddit MachineLearning
python3 -m learn_signal_hub.collectors.video --query "AI Agent 教程"
python3 -m learn_signal_hub.collectors.video --subtitle-file subtitle.txt  # 字幕文本摘要
python3 -m learn_signal_hub.collectors.favorites list
```

加 `--sample` 可离线运行（favorites 用 `sample` 子命令）。

## 数据在哪

- 数据库：`data/learning_router.db`（SQLite，可用 `--db` 或配置改）
- 收藏文件：`data/favorites.json`
- 两者都在 .gitignore 中，不会提交到 GitHub。备份就是复制这两个文件。

## 公网页面（GitHub Pages）

公网地址：https://xiyangsuna.github.io/LearningRouter/ ，纯静态公开版，搜索、标签/来源过滤、排序、每日简报、学习路径都能用，收藏/已读存在访客浏览器 localStorage。

- **自动更新**：GitHub Actions 工作流 `.github/workflows/update-site.yml` 每小时自动采集、刷新 `docs/data.json` 并提交回 GitHub，Pages 自动重新发布。
- **手动触发**：仓库 Actions 页 →「更新公网学习聚合页面」→ Run workflow。
- **本地立即刷新**：`python3 -m learn_signal_hub.cli build-site` 后提交推送 `docs/` 变化；`--sample` 用离线样例，`--from-db` 用本地数据库公开条目（排除个人收藏）。
- 公网数据只含公开聚合条目和简报，不含个人收藏、笔记等私人数据；完整版功能在本地 `serve` 运行。

## 个性化推荐（v1.3）

```bash
python3 -m learn_signal_hub.cli profile init          # 引导：目标岗位/已掌握技能/目标证书
python3 -m learn_signal_hub.cli profile show          # 看掌握度与差距
python3 -m learn_signal_hub.cli state mark <id或URL> completed   # 学完了（另有 read/favorite/skipped）
python3 -m learn_signal_hub.cli recommend --explain   # 推荐 + 中文理由 + 分量
python3 -m learn_signal_hub.cli route                 # 完整推荐路线（分阶段 + 周计划）
python3 -m learn_signal_hub.cli route --variant fast --hours 8 --explain  # 快速版 + 分量
python3 -m learn_signal_hub.cli state export --output state.json  # 导出到公网页导入
```
