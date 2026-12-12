# 配置说明

复制 `config.example.json` 为 `config.json` 后修改；不配置也能用内置默认值运行。加载顺序：`--config` 参数 > 环境变量 `LEARNING_ROUTER_CONFIG` > 仓库根目录 `config.json` > 内置默认。你的配置会与默认值深合并，只写要改的部分即可。

## interests（兴趣权重）

```json
"interests": {"AI": 1.0, "Agent": 1.0, "RAG": 0.9, "Python": 0.8}
```

标签名与打标体系一致：AI、Agent、RAG、Python、Frontend、Backend、Video、Paper、Project、Data、DevOps、Security、Mobile、Math、English、Career、Course、Discussion。权重 0–1，越高排序越靠前；interests 写了就整体替换默认偏好，删掉某个标签即不再偏好它。收藏/反馈推导的个人化权重会在此基础上叠加。

## sources（信息源）

每个源都有 `enabled` 开关，关掉后 `collect` 不再采集它：

| 源 | 参数 | 说明 |
|---|---|---|
| github | query, per_page | Search API 关键词与条数 |
| rss | feeds[] | RSS/Atom 地址列表，增删博客改这里 |
| arxiv | query, max_results | arXiv 查询语法，如 `cat:cs.AI OR cat:cs.CL` |
| hackernews | query, hits_per_page | HN 检索词 |
| v2ex | — | 热门主题，无参数 |
| reddit | subreddits[], limit | 版块列表 |
| video | query, max_results | Bilibili/YouTube 元数据搜索词 |
| favorites | file | 个人收藏文件路径 |

## 其他

- `database`：SQLite 路径，默认 `data/learning_router.db`
- `brief.top_n`：简报精选条数

## 环境变量（密钥只放这里）

| 变量 | 用途 | 必需 |
|---|---|---|
| `LEARNING_ROUTER_LLM_API_KEY` 或 `OPENAI_API_KEY` | LLM 摘要升级 | 否，无则规则摘要 |
| `LEARNING_ROUTER_LLM_BASE_URL` | OpenAI 兼容接口地址，默认 `https://api.openai.com/v1` | 否 |
| `LEARNING_ROUTER_LLM_MODEL` | 模型名，默认 `gpt-4o-mini` | 否 |
| `YOUTUBE_API_KEY` | YouTube Data API v3 元数据采集 | 否，无则离线样例 |
| `LEARNING_ROUTER_CONFIG` | 配置文件路径 | 否 |

不要把密钥写进代码、config.json 或提交到 GitHub。
