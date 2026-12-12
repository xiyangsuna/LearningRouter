# 路线图

原则：真的好用优先——先修可用性阻断，再补迁移/部署等「进得来、出得去、跑得起」的基础，最后才扩功能。不堆摆设功能。

## 已完成（本轮）
- demo / doctor、OPML 与书签 HTML 导入导出、CSV 导出、人话报错、LICENSE/CI/Docker/贡献与变更文档。
- **全平台扩展 Phase A（v1.1.0）**：八类信息体系（资讯/论文/项目/课程/证书/岗位/工具模型/视频）+ 7 个新采集通道（HF/MCP 注册表/Product Hunt/课程/岗位/证书/GitHub Releases）+ RSS 官方订阅包 + YouTube 频道 RSS + 岗位技能雷达 + 频道化界面与来源健康。设计与验收见 [docs/design-all-platform.md](docs/design-all-platform.md)。

- **全平台扩展 Phase B（v1.2.0）**：课程增量发现（DeepLearning.AI sitemap + Google Skills 目录，外部课程 97 门）+ 链接存活检查（失效自动标记/退出路径、`cert-check` 报告）+ 证书↔课程备考映射（26 张全覆盖）+ OpenRouter/Ollama 模型目录 + 雷达非技能桶修复、14 天趋势与「我的技能差距」+ 前端全面重设计（频道开关台、雷达信号条、深色模式；见 docs/design-frontend.md）。证据：87/87 测试通过；联网实测课程 97 门（DLAI 42/Google 16）、模型 24 条、证书复核报告 docs/cert-liveness-report.md。

## 全平台扩展后续（Phase C，见设计文档）
- Phase C：技能图谱可视化、跨平台同一事件聚合（同一模型发布多源合并）、周报、个人技能画像与证书推荐、课程完成状态、来源健康历史曲线、更多中文源（B 站 UP 主 RSSHub 式公开源评估）。

## P2（后续，按价值排序，未承诺时间）
1. **全文抓取与离线阅读**：对摘要型 RSS 抓原文正文提取（对标 Miniflux/FreshRSS 全文抓取、Karakeep 页面存档），存本地可搜索；需处理版权与 robots，只存个人使用。
2. **移动端同步**：Fever / Google Reader 兼容 API 或至少只读 JSON 订阅端点，让 Reeder/NetNewsWire 等现成客户端能同步已读/收藏（对标 FreshRSS/Miniflux）；本地服务无鉴权前不暴露公网。
3. **规则过滤**：按关键词/来源自动隐藏、置顶、打标的规则引擎（对标 FreshRSS/Miniflux 过滤规则），规则存 config 可导入导出。
4. **复习闭环**：学习卡片间隔重复（SRS）与进度统计，让「收藏→学完」有回路。
5. **去重质量**：正文 SimHash/向量相似度去重，处理转载改标题的情况；先用真实数据评估误杀率再上。
6. **采集健康度**：每源成功率/延迟/条数统计与失效订阅提醒（对标 FreshRSS 订阅统计），doctor 输出更细。
7. Reddit OAuth、更多官方 API 信息源；LLM 分类/摘要效果评估集。

## 明确不做
- 多用户账号/团队协作、公网部署完整版（保持本地单用户 + 公网只读静态版的定位）。
- 违规爬取、搬运原视频/全文再分发。
