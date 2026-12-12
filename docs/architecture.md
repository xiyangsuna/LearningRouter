# 架构说明

## 定位

LearningRouter 是全平台学习信息中枢：聚合资讯、论文、项目、课程、证书、岗位信号、工具/模型、视频八类学习信息，处理成学习卡片、每日简报、练习题、小项目想法、学习路径与岗位技能雷达。只用 Python 标准库，零安装可跑。全平台设计见 [design-all-platform.md](design-all-platform.md)。

## 数据流

```text
信息源（15 通道）          聚合处理                              学习转化
资讯 RSS包/HN/V2EX/Reddit ─┐
论文 arXiv/HF Papers      ─┤
项目 GitHub/Releases      ─┤  采集 → 清洗去重 → 分类打标 → 摘要提炼 → 评分排序 → 每日简报（分频道）
课程 MS Learn/种子        ─┤        (URL/标题)   (技能词典+难度) (规则/LLM)  (兴趣+类型修正) ↘ 学习卡片+练习题
证书目录 26 张            ─┤                                                        ↘ 小项目想法
岗位 HN/RemoteOK/Arbeitnow─┤                                                        ↘ 学习路径（只排可学条目）
工具 HF模型/MCP/PH        ─┤                                                        ↘ 岗位技能雷达（技能计数）
视频 YouTube RSS/Bilibili ─┤
个人收藏                  ─┘  SQLite 存储：条目/收藏/已读/笔记/反馈/source_health/job_signals
                         ↑            └── 个人化权重反哺排序
              CLI（collect/brief/radar/add/import/list/search/path/export/serve/build-site/doctor）
              Web（仪表盘 + JSON API，标准库 http.server）+ 公网静态站（docs/，Pages）
```

## 核心模型

`LearningItem`（`learn_signal_hub/models.py`）统一所有来源：标题、URL、来源、类型、摘要、作者、标签、发布时间、热度、扩展字段。全平台字段：`item_type`（八类：news/paper/project/course/cert/job/tool/video）、`platform`（展示平台）、`skills`（技能词典子集）、`job_skills`（岗位技能需求）。未显式给定时由 `source_type`/`source` 自动推导，旧数据与旧数据库兼容（storage 加列迁移 + 读取推导兜底）。URL 规范化和内容哈希用于去重，`id` 即内容哈希；同一颁发机构页面挂多张证书时按考试代码区分、不合并。

## 模块边界

- `collectors/`：只负责把外部信息变成 `LearningItem`。每个采集器有 `parse_*`（纯解析，可离线测）、`fetch_*`（联网）、`sample_items()`（离线样例）、独立 CLI。15 个通道：github/rss（16 源官方订阅包，含 sitemap 适配）/arxiv/hackernews/v2ex/reddit/video/favorites + huggingface（Daily Papers+趋势模型）/mcp_registry/producthunt/courses（MS Learn API+精选种子）/jobs（HN 招聘+Remote OK+Arbeitnow）/certs（26 张证书目录）/github_releases。`collect_all()` 是注册表：按配置逐源采集，单源失败降级样例并记录错误，不影响其他源；`PUBLIC_SOURCE_NAMES` 定义公网可见源（个人收藏永不进公网）。
- `skills.py`：岗位技能词典与雷达聚合。`extract_job_skills` 词边界抽取（javascript 不误触发 Java），`job_radar` 输出技能提及数与占比；打标时同步派生条目 `skills`。
- `pipeline/`：去重打标（在 rss_aggregator，含证书同 URL 按代码区分）、`summarize` 摘要、`scoring` 评分（类型修正+长效新鲜度）、`learning` 学习转化（路径只排可学类型）、`daily_brief` 简报（分频道小节+岗位雷达+课程证书动态）。不直接联网（LLM 摘要除外，且失败自动降级），方便离线测试。
- `storage.py`：SQLite 持久化。入库按规范化 URL/哈希去重，重复采集只更新内容字段，不覆盖收藏/已读/笔记/反馈。`personal_tag_weights()` 由个人状态推导标签权重。新增 `source_health`（每源最近成功/失败）与 `job_signals`（按日技能计数）表；`list_items` 支持 `item_type`/`platform` 过滤，`stats` 含 by_type/by_platform。
- `site.py`：公网数据组装（频道、雷达、证书目录、课程、来源健康、分频道简报），卡片 `meta` 只透传白名单公开字段，私人状态不进公网。
- `web/server.py`：标准库 ThreadingHTTPServer，仪表盘静态页 + JSON API。本地单用户，无鉴权，不暴露公网。FastAPI 是可选依赖，封装同一套 storage/pipeline 即可。
- `cli.py`：统一入口，子命令 collect/brief/add/import/list/search/path/export/serve/build-site。
- `config.py`：JSON 配置（信息源 + 兴趣权重），与内置默认值深合并。密钥只走环境变量。

## 评分

`pipeline/scoring.py`：热度（对数）35% + 新鲜度衰减 30% + 兴趣相关性（支持权重字典）35% + 可运行项目加分 + 类型修正（工具/课程 +0.05、在考证书 +0.03、退役证书 −0.08、岗位按技能与兴趣交集最高 +0.10）+ 个人化分（收藏 +0.20、喜欢 +0.25、不喜欢 −0.25、已读 −0.10、与收藏标签相似度 ±0.20 封顶）。新鲜度半衰期按类型：资讯/项目 14 天、论文/岗位 21 天、课程 90 天、证书 180 天。

## 摘要

`pipeline/summarize.py`：规则版默认（切句、要点、难度、前置知识）。配置 `LEARNING_ROUTER_LLM_API_KEY`（或 `OPENAI_API_KEY`）后走 OpenAI 兼容接口，任何失败自动降级规则版。

## 扩展原则

- 新信息源 = 新增一个 collector（parse/fetch/sample 三件套）+ 在 `collectors/__init__.py` 注册 + 配置里加一项，输出 `LearningItem` 即可接入全流水线。
- LLM 摘要/分类可插拔，不改数据模型。
- 个人数据（数据库、收藏文件、config.json）都在 .gitignore 里，不会误提交。
