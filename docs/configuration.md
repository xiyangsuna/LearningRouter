# 配置说明

复制 `config.example.json` 为 `config.json` 后修改；不配置也能用内置默认值运行。加载顺序：`--config` 参数 > 环境变量 `LEARNING_ROUTER_CONFIG` > 仓库根目录 `config.json` > 内置默认。你的配置会与默认值深合并，只写要改的部分即可。

## interests（兴趣权重）

```json
"interests": {"AI": 1.0, "Agent": 1.0, "RAG": 0.9, "Python": 0.8}
```

标签名与打标体系一致：AI、Agent、RAG、Prompt、MCP、Eval、LLM、FDE、Python、Java、Frontend、Backend、Video、Paper、Project、Data、DevOps、Security、Mobile、Math、English、Career、Course、Discussion、Job、Cert、Tool、Model、Release。权重 0–1，越高排序越靠前；interests 写了就整体替换默认偏好，删掉某个标签即不再偏好它。收藏/反馈推导的个人化权重会在此基础上叠加。默认 interests 已含 Java/Prompt/Eval/MCP/LLM（对齐求职方向）。

## sources（信息源）

每个源都有 `enabled` 开关，关掉后 `collect` 不再采集它：

| 源 | 参数 | 说明 |
|---|---|---|
| github | query, per_page | Search API 关键词与条数 |
| rss | feeds[] | 订阅列表：字符串 URL，或对象 `{name, url, platform, kind}`；默认 16 个官方源（OpenAI/DeepMind/Google AI/Microsoft Research/Azure/LangChain/HF/Meta Engineering/Spring/K8s/GitHub Changelog/量子位/InfoQ 中文/掘金/少数派/Product Hunt + Anthropic `kind: "sitemap"`）。单 feed 失败不影响其他 feed |
| arxiv | query, max_results | arXiv 查询语法，如 `cat:cs.AI OR cat:cs.CL` |
| hackernews | query, hits_per_page | HN 检索词 |
| v2ex | — | 热门主题，无参数 |
| reddit | subreddits[], limit | 版块列表（常被 403，自动降级） |
| video | query, max_results, youtube_channels[] | 先走 YouTube 频道 RSS（免 key，默认 9 频道），再尝试 Data API（需 key）与 Bilibili 元数据 |
| favorites | file | 个人收藏文件路径 |
| huggingface | papers_limit, models_limit | Daily Papers 与趋势模型条数 |
| mcp_registry | limit | MCP 官方注册表条数 |
| producthunt | limit | Product Hunt 公开 Feed 条数 |
| courses | limit | MS Learn 目录条数（另固定合并 15 条精选种子） |
| jobs | limit_per_source | HN 招聘/Remote OK/Arbeitnow 每源条数 |
| certs | — | 26 张证书目录，无参数 |
| github_releases | repos[] | 仓库列表（`owner/repo`），每仓取最新 2 个发布 |

`doctor` 会逐源报告健康状态（库中条数/最近成功/最近失败），采集后写入 `source_health` 表。

## 其他

- `database`：SQLite 路径，默认 `data/learning_router.db`
- `brief.top_n`：简报精选条数

## 环境变量（密钥只放这里）

| 变量 | 用途 | 必需 |
|---|---|---|
| `LEARNING_ROUTER_LLM_API_KEY` 或 `OPENAI_API_KEY` | LLM 摘要升级 | 否，无则规则摘要 |
| `LEARNING_ROUTER_LLM_BASE_URL` | OpenAI 兼容接口地址，默认 `https://api.openai.com/v1` | 否 |
| `LEARNING_ROUTER_LLM_MODEL` | 模型名，默认 `gpt-4o-mini` | 否 |
| `YOUTUBE_API_KEY` | YouTube Data API v3 搜索采集 | 否，无则走频道 RSS（免 key）与离线样例 |
| `LEARNING_ROUTER_CONFIG` | 配置文件路径 | 否 |

不要把密钥写进代码、config.json 或提交到 GitHub。

## my_skills（技能差距）

顶层 `my_skills` 是你已掌握的技能列表（如 `["Python", "Java", "Prompt"]`）。岗位雷达会把 Top 技能里不在此列表的算作「我的技能差距」，在简报、站点雷达、`radar --gap` 里展示，学习路径会优先排差距技能的条目。技能名与雷达词典对齐（AI/Agent/RAG/LLM/Python/Java/MCP/Eval/Frontend/Backend/Data/DevOps/Security/Prompt/Project 等）。

## 课程与模型子源

`sources.courses`：`sitemap_limit`（DeepLearning.AI sitemap 增量发现上限）、`google_limit`（Google Skills 目录上限）、`check_liveness`/`liveness_cap`（采集时链接存活检查开关与上限）。`sources.models`：`openrouter_limit`/`ollama_limit`（模型目录条数上限）。

## 个性化推荐（v1.3）

- `goal_role`：目标岗位（如 `Agent 开发工程师`），用于角色技能先验。
- `target_certs`：目标证书代码列表（如 `["AI-103"]`），备考映射课程在推荐中加权并显示备考进度。
- `recommend.top_n` / `recommend.review_favorite_days` / `recommend.review_completed_days`：推荐条数与复习提醒阈值。
- `route.variant`（`full` 完整版 / `fast` 快速版）、`route.hours_per_week`（每周可投入小时，默认 5）、`route.gap_threshold`（雷达占比达到该值且未熟练的技能进路线目标，默认 0.15）：完整推荐路线设置。
- 仪表盘保存的画像（数据库）优先于配置文件；算法见 `docs/recommendation.md`。
