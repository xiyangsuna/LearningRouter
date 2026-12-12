# 架构说明

## 定位

LearningRouter 是个人学习聚合平台：聚合多源学习信息，处理成学习卡片、每日简报、练习题、小项目想法和学习路径。只用 Python 标准库，零安装可跑。

## 数据流

```text
信息源                    聚合处理                              学习转化
GitHub API  ─┐
RSS/博客    ─┤
arXiv       ─┤  采集 → 清洗去重 → 分类打标 → 摘要提炼 → 评分排序 → 每日简报
Hacker News ─┤        (URL/标题)   (18类+难度) (规则/LLM)  (兴趣+个人化) ↘ 学习卡片+练习题
V2EX/Reddit ─┤                                                        ↘ 小项目想法
视频元数据  ─┤                                                        ↘ 学习路径
个人收藏    ─┘  SQLite 存储：条目/收藏/已读/笔记/反馈 ── 个人化权重反哺排序
                         ↑
              CLI（collect/brief/add/import/list/search/path/export/serve/build-site）
              Web（仪表盘 + JSON API，标准库 http.server）
```

## 核心模型

`LearningItem`（`learn_signal_hub/models.py`）统一所有来源：标题、URL、来源、类型、摘要、作者、标签、发布时间、热度、扩展字段。URL 规范化和内容哈希用于去重，`id` 即内容哈希。

## 模块边界

- `collectors/`：只负责把外部信息变成 `LearningItem`。每个采集器有 `parse_*`（纯解析，可离线测）、`fetch_*`（联网）、`sample_items()`（离线样例）、独立 CLI。`collect_all()` 是注册表：按配置逐源采集，单源失败降级样例并记录错误，不影响其他源。
- `pipeline/`：去重打标（在 rss_aggregator）、`summarize` 摘要、`scoring` 评分、`learning` 学习转化、`daily_brief` 简报。不直接联网（LLM 摘要除外，且失败自动降级），方便离线测试。
- `storage.py`：SQLite 持久化。入库按规范化 URL/哈希去重，重复采集只更新内容字段，不覆盖收藏/已读/笔记/反馈。`personal_tag_weights()` 由个人状态推导标签权重。
- `web/server.py`：标准库 ThreadingHTTPServer，仪表盘静态页 + JSON API。本地单用户，无鉴权，不暴露公网。FastAPI 是可选依赖，封装同一套 storage/pipeline 即可。
- `cli.py`：统一入口，子命令 collect/brief/add/import/list/search/path/export/serve/build-site。
- `config.py`：JSON 配置（信息源 + 兴趣权重），与内置默认值深合并。密钥只走环境变量。

## 评分

`pipeline/scoring.py`：热度（对数）35% + 新鲜度衰减 30% + 兴趣相关性（支持权重字典）35% + 可运行项目加分 + 个人化分（收藏 +0.20、喜欢 +0.25、不喜欢 −0.25、已读 −0.10、与收藏标签相似度 ±0.20 封顶）。

## 摘要

`pipeline/summarize.py`：规则版默认（切句、要点、难度、前置知识）。配置 `LEARNING_ROUTER_LLM_API_KEY`（或 `OPENAI_API_KEY`）后走 OpenAI 兼容接口，任何失败自动降级规则版。

## 扩展原则

- 新信息源 = 新增一个 collector（parse/fetch/sample 三件套）+ 在 `collectors/__init__.py` 注册 + 配置里加一项，输出 `LearningItem` 即可接入全流水线。
- LLM 摘要/分类可插拔，不改数据模型。
- 个人数据（数据库、收藏文件、config.json）都在 .gitignore 里，不会误提交。
