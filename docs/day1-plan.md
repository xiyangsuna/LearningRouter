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

## 完整版（2026-12-12 一口气做完）

原计划 Day 2 / Day 3 / 之后的内容已全部提前完成，不再按天拆分：

- 采集器：GitHub、RSS、arXiv、Hacker News、V2EX、Reddit、Bilibili/YouTube 元数据、个人收藏（add/list/import）
- SQLite 持久化：条目、收藏、已读、笔记、喜欢/不喜欢反馈，入库去重，搜索/标签过滤
- 聚合处理：摘要提炼（规则版 + 可选 LLM 环境变量配置）、18 类标签 + 难度分级、个人化评分
- 学习转化：学习卡片、练习题、小项目想法、学习路径
- 平台入口：统一 CLI（collect/brief/add/import/list/search/path/export/serve）、标准库 Web 服务 + JSON API + 仪表盘页面
- 配置：config.example.json（信息源开关/参数、兴趣权重）
- 测试：现 46 个测试覆盖采集/存储/流水线/CLI/Web/公网站点/安全健壮性，离线可跑

后续方向（可选）：真实信息源长期调优、LLM 摘要效果、向量检索去重/推荐、部署与定时采集。
