# 使用指南

## 安装与启动

无需安装，Python 3.10+ 即可：

```bash
git clone https://github.com/ssz0231/LearningRouter.git
cd LearningRouter
python3 -m learn_signal_hub.cli collect --sample   # 离线样例采集入库
python3 -m learn_signal_hub.cli serve --port 8000  # 打开 http://127.0.0.1:8000/
```

可选安装为命令：`pip install -e .` 后可用 `learning-router` 命令。

## 日常流程

1. **采集**：`collect` 联网采集全部启用信息源并入库去重；`collect --sample` 用离线样例；`collect --source arxiv --source hackernews` 只采指定源。
2. **看简报**：`brief` 输出 Markdown 每日简报（今日信号、主题分组、学习卡片、3 个小项目建议）；`brief --output output/brief.md` 写文件。
3. **收藏与反馈**：网页仪表盘里点收藏/已读/👍/👎/笔记，或 CLI `add <url> --title ... --tags AI,Python`。反馈会反哺排序：喜欢的同类内容往前排，不喜欢的往后排。
4. **学习路径**：`path --topic AI` 按难度（入门→进阶→高级）生成路径；网页里点「学习路径」也可看。
5. **导出**：`export --format md|json --output <文件>`。

## 个人收藏导入

`import <文件>` 支持三种格式：

- JSON 数组：`[{"url": "...", "title": "...", "summary": "...", "tags": ["AI"], "note": "..."}]`
- CSV：表头含 `url,title,summary,tags`
- 纯文本：每行一个 URL

收藏同时写入 `data/favorites.json` 和数据库，并自动标为收藏。

## 单个采集器

每个采集器都能独立运行并输出 JSON，方便调试或当独立小工具用：

```bash
python3 -m learn_signal_hub.collectors.github_trending --query "ai agent"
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
