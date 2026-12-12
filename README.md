# LearningRouter · 个人学习聚合平台

把各个地方的学习信息聚合进来，处理成你能真正学的东西：学习卡片、每日简报和可做的小项目。

不是新闻聚合，是**学习信号聚合**。信息进来之后，要回答三个问题：这是什么、为什么值得学、我下一步能做什么。

## 信息源（所有地方）

| 来源 | 采集方式 | 状态 |
|---|---|---|
| GitHub Trending / Search / Release | GitHub 官方 Search API | ✅ Day 1 已实现 |
| RSS / 技术博客 | RSS / Atom 标准订阅 | ✅ Day 1 已实现 |
| arXiv / Papers with Code | arXiv API | 计划中 |
| Bilibili / YouTube | 只取元数据和字幕做摘要，不搬运原视频 | 计划中 |
| Hacker News / Reddit / V2EX | 官方 API / RSS | 计划中 |
| 官方文档 / 课程 / awesome 列表 | RSS / GitHub | 计划中 |
| 个人收藏 | 手动添加链接、笔记 | 计划中 |

采集原则：优先 API 和 RSS，遵守来源的 robots 与服务条款，低频抓取，不做违规爬取。

## 聚合处理流水线

1. **采集**：定时从各信息源拉取，统一成 `LearningItem`
2. **清洗去重**：URL 规范化、内容哈希、标题相似度，同一个东西不重复推
3. **分类打标**：主题（AI / Agent / RAG / Python / 前端…）、类型（教程 / 项目 / 论文 / 资讯）、难度
4. **摘要提炼**：一句话、3 个要点、为什么值得学、前置知识（MVP 用规则和原文摘要，后续接 LLM）
5. **评分排序**：热度 + 新鲜度 + 与你兴趣的相关性 + 可运行性
6. **学习转化**：学习卡片、练习题、小项目想法、学习路径
7. **个人化**：收藏、已读、笔记、反馈，调整后续推荐权重

## 使用工具 / 技术栈

- **语言**：Python 3.10+ 为主，平台前端后续用 TypeScript / Next.js
- **MVP 依赖**：只用 Python 标准库，零安装即可离线运行
- **后端（后续）**：FastAPI、SQLite 起步，够了再换 Postgres
- **采集（后续）**：httpx、feedparser；MVP 用 urllib + xml 标准库
- **AI（后续）**：大模型 API 做摘要和分类，向量检索做去重和推荐
- **质量**：pytest 风格测试、中文 README、每个模块可单独运行

## 每天 3 个项目怎么拆

每天的 3 个项目就是平台的 3 个模块，一天一天往上搭，每个模块也能单独当一个 GitHub 项目看：

- **工具型**：一个采集器或 CLI，解决一个具体问题
- **应用型**：平台的一个功能，比如收藏、已读、标签筛选
- **学习型**：复刻一个热门项目的小版本，写清楚原理

Day 1 已完成：

1. `collectors/github_trending.py` — GitHub 热门项目采集（Search API + 离线样例兜底）
2. `collectors/rss_aggregator.py` — RSS 解析、去重、关键词打标
3. `pipeline/scoring.py` + `pipeline/daily_brief.py` — 评分排序，生成每日学习简报

## 怎么运行（离线，无需安装）

```bash
cd learning-router

# 生成每日学习简报（离线样例数据）
python3 -m learn_signal_hub.daily_brief --sample

# 写到文件
python3 -m learn_signal_hub.daily_brief --sample --output output/brief.md

# 单独跑采集器
python3 -m learn_signal_hub.collectors.github_trending --sample
python3 -m learn_signal_hub.collectors.rss_aggregator

# 跑测试（无 pytest 时直接运行）
python3 tests/test_dedup_tagging_scoring.py
# 有 pytest 时
python3 -m pytest -q
```

联网采集 GitHub 热门项目（可选）：

```bash
python3 -m learn_signal_hub.collectors.github_trending --query "ai agent"
```

## 目录结构

```text
learn_signal_hub/
  models.py                 # LearningItem 数据模型
  collectors/
    github_trending.py      # GitHub 采集
    rss_aggregator.py       # RSS 聚合、去重、打标
  pipeline/
    scoring.py              # 评分排序
    daily_brief.py          # 每日简报生成
  daily_brief.py            # 命令行入口
sample_data/                # 离线样例数据
tests/                      # 去重、打标、评分测试
docs/                       # 架构和每日计划
```

## 下一步

见 `docs/day1-plan.md`。简要说：Day 2 加 arXiv 和视频字幕摘要，Day 3 加收藏/已读和 Web 界面，之后再接 LLM 摘要和个人化推荐。
