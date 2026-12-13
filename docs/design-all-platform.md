# LearningRouter 全平台扩展设计：从学习信号聚合到全平台学习信息中枢

> 状态：设计已落地 Phase A（本文档与实现同步交付）
> 日期：2026-12-12
> 用户决策：**全都要：资讯 + 论文 + 项目 + 课程 + 证书 + 岗位信号**，另含工具/模型与视频。
> 数据源实测依据：同日逐个真实请求验证（端点、鉴权、限流、真实样本），不可行源明确标注替代路线，不假装可用。

## 1. 产品定位

LearningRouter 原定位是「学习信号聚合」：把 GitHub / RSS / arXiv / Hacker News / V2EX / Reddit / 视频元数据 / 个人收藏 8 个来源处理成学习卡片、每日简报和学习路径。

全平台扩展把定位升级为 **全平台学习信息中枢**：

- 信息面从 8 个来源扩到 8 类信息、16+ 个采集通道，覆盖一个 AI/Agent/Java 学习者每天真正会看的全部平台；
- 每条信息进来之后仍然只回答三个问题：**这是什么、为什么值得学、我下一步能做什么**——聚合的终点是学习动作，不是信息流本身；
- 新增两类「决策信号」：**岗位技能雷达**（市场在要什么技能）和**证书动态**（哪些证书在考、哪些已退役、替代是什么），让学习路径和求职目标（上海/杭州 Agent、FDE、AI 应用、Java，15k–30k）对齐；
- 保持三条铁律：零第三方依赖（Python 标准库）、单源失败自动降级离线样例、只存标题+摘要+原文链接+署名（不抓全文、不绕登录、不搬运内容）。

## 2. 信息分类体系（8 类）

统一条目新增 `item_type` 字段，八类信息一等公民化（旧 `source_type` 保留兼容）：

| item_type | 中文 | 包含 | 旧 source_type 映射 |
|---|---|---|---|
| `news` | 资讯 | 官方博客、媒体、社区热帖、产品发布 | article / discussion |
| `paper` | 论文 | arXiv、HF Daily Papers | paper |
| `project` | 项目 | GitHub 仓库、开源项目 | project |
| `course` | 课程 | 外部课程目录（MS Learn 等） | course |
| `cert` | 证书 | 证书目录与退役/替代动态 | cert |
| `job` | 岗位 | 招聘帖与技能需求信号 | job |
| `tool` | 工具/模型 | MCP Server、模型发布、框架 Release、新工具 | tool / model / release |
| `video` | 视频 | YouTube / Bilibili 元数据 | video |

`platform` 字段记录展示平台（GitHub、Hugging Face、Microsoft Learn、量子位、Remote OK…），与内部 `source`（采集器名）分离：同一采集器可产出多个平台（如 RSS 包、视频双平台），同一平台也可被多个采集器覆盖。

## 3. 来源矩阵

### 3.1 已有 8 个采集通道（保留并增强）

| 通道 | 平台 | 类型 | 增强点 |
|---|---|---|---|
| github | GitHub | project | 增加多组主题查询（agent/rag/mcp/spring-ai/llm-eval）可配置 |
| rss | 多平台 | news | 默认订阅包从空扩到 16 个已验证官方源（见 §3.3），支持带平台名的订阅条目与 Anthropic sitemap 特殊源 |
| arxiv | arXiv | paper | 不变（礼仪间隔由低频调度保证） |
| hackernews | Hacker News | news | 不变；岗位帖由 jobs 通道单独消费 |
| v2ex | V2EX | news | 不变 |
| reddit | Reddit | news | 未授权 JSON 实测 403，保留降级路径（失败→样例），长期走官方 OAuth 再评估 |
| video | YouTube / Bilibili | video | 新增 YouTube 频道 RSS（免 API key，9 个已验证频道），与 Data API/Bilibili 并行、任一失败不影响其他 |
| favorites | 个人收藏 | 任意 | 不变，永不进公网数据 |

### 3.2 新增 8 个采集通道（Phase A 全部落地）

| 通道 | 端点（已实测） | 鉴权/限流 | 类型 | 离线降级 |
|---|---|---|---|---|
| huggingface | `huggingface.co/api/daily_papers`、`api/models?sort=trendingScore` | 无需鉴权 | paper + tool（模型） | 内置样例（按真实结构） |
| mcp_registry | `registry.modelcontextprotocol.io/v0/servers` | 无需鉴权 | tool | 内置样例 |
| producthunt | `producthunt.com/feed`（Atom） | 无需鉴权（GraphQL 需 OAuth，不用） | tool | 内置 Atom 样例 |
| courses | `learn.microsoft.com/api/catalog/`（JSON）+ 人工种子 | 无需鉴权 | course | 种子目录本身即离线数据 |
| jobs | HN Algolia（Who is Hiring 评论）、`remoteok.com/api`、`arbeitnow.com/api/job-board-api` | 无需鉴权；RemoteOK 条款要求回链署名；Arbeitnow 50 次/分钟 | job | 内置样例岗位 |
| certs | 人工维护目录（官方链接逐个实测） | — | cert | 目录即数据，含退役状态 |
| github_releases | `github.com/{repo}/releases.atom`（12 个关键仓库） | 无需鉴权（Atom 不吃 API 限流） | tool（release） | 内置样例 |
| rss_pack | 16 个官方 RSS + Anthropic sitemap | 无需鉴权 | news | 逐源降级，单源失败不丢其他源 |

另：OpenRouter 模型目录与 Ollama 模型库已实测可用，归入 huggingface 通道的「模型动态」扩展位（Phase A 先做 HF 模型趋势，OpenRouter/Ollama 作为同通道的可选子源在配置中预留，见 §9 路线图 B 期细化）。

### 3.3 RSS 默认订阅包（16 源，逐个实测可解析）

OpenAI、Google DeepMind、Google AI Blog、Microsoft Research、Microsoft Azure、LangChain、Hugging Face、Meta Engineering、Spring、Kubernetes、GitHub Changelog、量子位、InfoQ 中文、掘金、少数派 + Anthropic（无 RSS，走官方 sitemap 的 /news/ 增量，已验证）。

实测样本（2026-12-12）：OpenAI「Introducing GPT-6.3 Astra」、LangChain「December 2026 LangChain Newsletter: State of Agent Engineering」、量子位「谷歌新版 AlphaFold 模型发布」、InfoQ 中文「快手 Vision 设计 Agent 的多智能体与人机协同实践」。

中文源结论：量子位、InfoQ 中文、掘金、少数派均有官方 RSS 且当日有更新；机器之心无 RSS，走人工精选导入（收藏通道），不爬站。

### 3.4 YouTube 频道 RSS（9 个已验证，免 key）

OpenAI、Google DeepMind、Two Minute Papers、Andrej Karpathy、LangChain、Hugging Face、Microsoft Developer、SpringDeveloper、Fireship。频道 ID 逐个以 Feed 返回的频道名核对；原候选 Yannic Kilcher 频道 ID 实测 404，已剔除不收录。

### 3.5 课程聚合（分级接入）

| 平台 | 实测 | 接入 |
|---|---|---|
| Microsoft Learn | 目录 API 200 JSON（模块：标题/等级/角色/产品/时长） | API 直连，按 AI 相关产品/科目过滤 |
| DeepLearning.AI / Google Skills | Sitemap 200 | 人工种子 + Sitemap 增量（种子先行，增量为 B 期） |
| AWS Skill Builder / Coursera / edX | 无公开目录 API（Coursera 405、edX 401 实测） | 人工种子目录，只存标题/链接/技能，不爬目录 |

种子课程标注 `curated: true` 与平台、免费与否、技能映射；定位是「外部课程目录 + 技能映射」，不搬运课程内容。

### 3.6 证书目录（先纠错，再扩充到 20+）

实测发现旧目录 2 张已退役，必须先修：

- **AWS ML Specialty (MLS-C01)** 2026-03-31 退役 → 替代 AIF-C01 / MLA-C01 / AIP-C01；
- **Azure AI-102** 2026-06-30 退役 → 替代 AI-103（新增 Agent/Foundry/MCP 内容）、AI-901；
- **TensorFlow Developer Certificate** 2024 年关闭 → 只标注退役作避坑提示，不作可考推荐。

新目录 20+ 张：AWS 三张、Azure 两张、Google 两张、腾讯云三张（含与 FDE 方向直接对口的**腾讯云人工智能前沿部署工程师 (FDE)**）、阿里云 ACP、华为 HCIP-AI、百度智能云、CKA、CKAD、Databricks 两张、Snowflake、NVIDIA、Oracle Java OCP、GitHub Foundations、PMP、软考系统架构设计师。每张含：颁发机构、考试代码、等级、有效期、技能、官方链接、状态（在考/已退役）、替代指向、最近核实日期。退役证书不删除，标注状态并给出替代——这本身就是给学员的避坑价值。Anthropic 证书未经官网实测，不收录。

### 3.7 岗位技能信号

合法公开源三路：HN「Who is Hiring」月帖评论（Algolia 公开接口）、RemoteOK API（回链署名）、Arbeitnow API。产出不是搬运 JD，而是**技能需求聚合**：从岗位文本抽取技能关键词计数，生成岗位技能雷达（Top 技能、提及率、按日趋势入库 `job_signals` 表）。Boss 直聘/拉勾等登录墙平台不爬取；用户可把自己看到的 JD 文本粘贴进收藏做单条抽取（本地处理）。

## 4. 统一条目模型扩展

`LearningItem` 新增字段（全部带默认值，旧数据/旧代码兼容）：

```text
platform: str        # 展示平台：GitHub / Hugging Face / Microsoft Learn / 量子位 …
item_type: str       # 八类之一；为空时由 source_type 推导
skills: list[str]    # 命中的技能词典条目（tags 的技能子集 + 岗位技能）
job_skills: list[str]# 岗位条目抽取的技能需求（仅 job 类型有意义）
```

`extra` 继续承载类型专属结构化数据：课程（平台/免费/时长/等级）、证书（code/issuer/status/replaces/official_url）、岗位（company/location/remote/salary）、模型（downloads/likes/pipeline）、Release（repo/version）、MCP（server name/version/transport）。

存储迁移：`items` 表新增 `platform / item_type / skills_json / job_skills_json` 四列，启动时以 `PRAGMA table_info` 守卫做幂等 `ALTER TABLE`，旧库不丢数据；新增 `source_health`（每源最后成功/失败/条数）与 `job_signals`（按日技能提及聚合）两表。

## 5. 技能词典（对齐求职方向）

打标词典从 18 类扩展，技能层面对齐用户求职方向（Agent / RAG / Prompt / Java / FDE / 评测 / Python / 前端 / 后端 / 数据 / 安全）：

- 保留：AI、Agent、RAG、Python、Frontend、Backend、Video、Paper、Project、Data、DevOps、Security、Mobile、Math、English、Career、Course、Discussion；
- 新增：**Java**（java/spring/spring boot/jvm）、**Prompt**（prompt/提示词/few-shot）、**Eval**（评测/eval/benchmark/langfuse/trace）、**MCP**（mcp/model context protocol）、**LLM**（大模型/llm/模型发布）、**FDE**（fde/前沿部署/私有化部署/客户交付）、**Job**（招聘/岗位/hiring）、**Cert**（证书/认证/exam）、**Tool**（工具/tool/mcp server）、**Model**（模型/model/开源权重）。

岗位技能抽取用独立的 `JOB_SKILL_KEYWORDS` 映射（规范技能名 → 中英关键词），雷达按规范名聚合，避免「React.js/ReactJS/react」碎片化。

## 6. 流水线变化

- **打标**：`tag_item` 同时产出 tags、skills、item_type、platform；岗位条目额外抽 `job_skills` 并合并进 skills。
- **评分**：在热度/新鲜度/相关性/个人化之上加类型修正——Release/工具与课程小幅加分（可立即动手学），在考证书加分、已退役证书降权（避坑），岗位条目按与兴趣技能的交集加分；新鲜度对课程/证书这类长效条目放宽衰减（无日期时给中性分而非惩罚）。
- **每日简报升级**：保留「今日学习信号」总榜，新增分频道小节：今日资讯、今日论文、今日项目与发布、岗位技能雷达（Top 技能 + 提及数）、课程与证书动态、今日工具与模型、今日视频。学习卡片只从可学条目（资讯/论文/项目/课程/视频/工具）精选，不拿岗位/证书凑卡片。
- **学习路径**：只排可学条目（排除岗位与证书条目），岗位雷达只作「市场热度」提示，不自动改路径。
- **来源健康**：每次 collect 后按源记录成功/失败/条数到 `source_health`；`doctor` 逐源报告健康状态。

## 7. 界面设计（频道一等公民）

公网静态页与本地仪表盘同步升级，保留现有视觉身份（浅色卡片 + 蓝色强调 + 深色模式自适应）：

- **频道过滤**：顶部频道 chips（全部/资讯/论文/项目/课程/证书/岗位/工具模型/视频）+ 平台下拉 + 标签/来源过滤并存；
- **岗位技能雷达**：横向条形榜（技能、提及数、占比），数据来自 `job_radar`；
- **课程频道**：课程条目专区（平台、免费标记、时长、技能）；
- **证书频道**：证书卡片带状态徽章（在考绿/已退役红 + 替代指向）、颁发机构、考试代码、官方链接；
- **来源健康面板**：每源条数、类型构成、最近发布时间、失败降级标记；
- **每日简报**：分频道小节与 Markdown 全文同步升级；
- 本地 API 新增 `GET /api/radar`、`GET /api/sources`，`/api/items` 支持 `item_type`/`platform` 过滤；CLI 新增 `radar` 命令。

## 8. 静态站与调度

沿用现有模式：GitHub Actions 每小时跑 `build-site`，采集全部公开源 → 生成 `docs/data.json`（新增 `channels`、`platforms`、`job_radar`、`certs`、`courses`、`source_health`、`brief_sections` 字段）→ 提交回仓库 → Pages 自动发布。离线/失败时每源自动降级内置样例，站点永不空白；数据来源说明如实标注「真实采集 / 部分降级 / 离线样例」。

限流纪律：GitHub Search 无鉴权 10 次/分钟、Core 60 次/小时——Releases 走 Atom 不吃 API 配额；arXiv 低频；RSS 逐源失败隔离；所有请求走统一 http_client（超时/重试/大小上限/协议校验）。

## 9. 分期路线与验收

### Phase A（本次交付）：全通道地基

范围：新模型/迁移、8 个新采集通道、RSS 默认包、YouTube 频道 RSS、技能词典扩展、简报分频道、岗位雷达、课程/证书频道、来源健康、站点与仪表盘频道化、测试与文档。
验收：
- [ ] `collect --sample` 覆盖全部通道且八类信息均有条目
- [ ] 至少 3 个新源联网实测拿到真实条目（标题可核对），失败源样例降级有记录
- [ ] 全量测试通过（CI 同款逐文件运行），demo/serve 不回归
- [ ] `build-site` 生成的 data.json 含 channels/job_radar/certs/courses/source_health 且八类均有真实或样例数据
- [ ] 证书目录 ≥20 张，MLS-C01/AI-102/TensorFlow 退役状态与替代正确
- [ ] 旧数据库打开不报错（迁移守卫），收藏/已读不丢

### Phase B：目录增量与模型动态细化（✅ 已交付 v1.2.0，2026-12-12）

范围：DeepLearning.AI/Google Skills Sitemap 增量发现新课；OpenRouter/Ollama 子源接入模型频道（价格/上下文/本地可跑标记）；证书链接月度存活复核脚本；课程死链自动标记。
验收：外部课程 ≥60 门且存活状态可查；模型频道含价格与上下文信息；证书复核报告可一键生成。
交付证据：联网实测外部课程 97 门（DeepLearning.AI sitemap 42、Google Skills 目录 16、Microsoft Learn 27、精选种子 25，去重后 97）；模型目录 24 条（OpenRouter 价格/上下文 + Ollama 规模/拉取数）；`cert-check` 复核 26 张证书官方链接：存活 23、失效 0、未知 3（报告 docs/cert-liveness-report.md）；`check-links` 首轮 60 门课程全部存活，失效课程自动退出学习路径。同期完成：证书↔课程备考映射（26 张全覆盖）、雷达非技能桶修复（English 不再污染排名）、14 天趋势（按发布日期回填）与技能差距、前端全面重设计（docs/design-frontend.md）。

### Phase C：信号深化（✅ 已交付 v1.5.0，2026-12-13）

范围：岗位雷达 14 天趋势与技能热度进学习路径提示；V2EX 酷工作节点岗位源；Reddit 官方 OAuth 评估；LLM 打标与规则打标效果评估集。
验收：雷达有连续趋势数据；路径页能看到「市场热度」标注；打标准确率有抽查报告。
交付证据：V2EX 酷工作公开 API 接入（招聘证据过滤+联系方式脱敏，`region=domestic`），雷达全部/国内/海外拆分（站点开关、CLI `--region`、`job_signals` 按地区存储）；掘金招聘与 OSChina 岗位 RSS 实测不可公开获取（`DOMESTIC_SOURCE_NOTES`）。同期交付：课程主技能证据化定标与定向发现（Security/MCP/Eval 缺口补齐，覆盖报告见站点 `course_skill_coverage`）、SRS 复习闭环、同一事件聚合、证书推荐、学习周报、技能自评校准、来源健康历史。144/144 测试通过。未做：Reddit OAuth（维持降级，健康历史暴露失败 streak）、LLM 打标评估集。

## 10. 明确不做（附合法替代）

| 平台 | 原因 | 替代 |
|---|---|---|
| 小红书 / 抖音 / 微信公众号 | 登录墙 + 反爬 + 条款 | 人工精选导入（收藏通道粘贴链接，只存链接与自拟摘要） |
| Boss 直聘 / 拉勾 | 登录墙、条款禁止、封号风险 | HN/RemoteOK/Arbeitnow 公开岗位源做技能信号 |
| X / Twitter | 官方 API 付费、无免费层 | 官方博客 RSS + HN + GitHub 覆盖同等信号 |
| Reddit（未授权 JSON） | 实测 403 | 保留降级；远期官方 OAuth 应用再评估 |
| 机器之心 | 无 RSS | 人工精选导入 |
| Coursera / edX 目录 API | 405 / 401 不可用 | 人工种子目录 + 链接存活检查 |
| Anthropic 博客 RSS | 无 RSS | 官方 sitemap /news/ 增量（已验证） |
| 全文抓取再分发 | 版权 | 只存标题+摘要+链接+署名，摘要用源自带描述 |

## 11. 风险与纪律

- **版权**：标题 + ≤400 字摘要 + 原文链接 + 来源署名；岗位只做技能聚合统计，不搬运整条 JD、不展示联系方式；RemoteOK 回链署名（其 API 条款要求）。
- **限流礼仪**：统一 http_client；GitHub 无鉴权时控制请求量，Actions 环境可用自带 Token 提额（可选）。
- **数据质量**：每源条目上限、去重沿用 URL 规范化 + 标题相似度；证书状态月度人工复核，脚本只报链接异常。
- **降级诚实**：站点与简报如实标注数据来源（真实采集/部分降级/离线样例），样例条目标记 `sample: true`，不冒充真实数据。
