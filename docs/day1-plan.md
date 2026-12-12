# 每日 3 个项目计划

每天的 3 个项目是平台的 3 个模块：工具型、应用型、学习型。

## Day 1（已完成，本地 MVP）

1. **工具型**：`collectors/github_trending.py` — GitHub Search API 采集热门项目，离线样例兜底，输出 JSON
2. **应用型**：`collectors/rss_aggregator.py` — RSS/Atom 解析，URL+标题去重，关键词打标
3. **学习型**：`pipeline/scoring.py` + `pipeline/daily_brief.py` — 评分排序，生成 Markdown 每日学习简报和学习卡片

验收：`python3 -m learn_signal_hub.daily_brief --sample` 能离线生成简报；`python3 tests/test_dedup_tagging_scoring.py` 全部通过。

## Day 2（建议）

1. arXiv 论文采集器（官方 API）
2. 视频元数据/字幕摘要（Bilibili/YouTube，只取元数据和字幕）
3. LLM 摘要接入（可选开关，无 key 时回退到规则摘要）

## Day 3（建议）

1. SQLite 存储：收藏、已读、笔记
2. Web 界面：今日信号列表、标签筛选、搜索
3. 每日定时任务：早上自动生成简报并推送到聊天

## 之后

- Hacker News / Reddit / V2EX 采集
- 学习路径和知识图谱（先做标签共现的简单版）
- 个人化推荐：用收藏/已读反馈调整评分权重
- 部署：Docker / Vercel，GitHub Actions 定时采集
