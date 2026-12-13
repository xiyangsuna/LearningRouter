"""模块 2：RSS / 博客聚合器。

- 只用标准库解析 RSS 2.0 和 Atom
- 去重：规范化 URL 哈希 + 标题相似度
- 打标：关键词规则（中英文），后续可换成 LLM 分类
采集原则：优先 API / RSS，遵守来源的 robots 与服务条款，不做违规抓取。
"""
from __future__ import annotations

import argparse
import difflib
import html as html_lib
import json
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

from ..http_client import fetch_text
from ..models import LearningItem, is_safe_http_url, normalize_url

TAG_KEYWORDS: dict[str, list[str]] = {
    "AI": ["ai", "llm", "llms", "大模型", "人工智能", "gpt", "transformer", "transformers",
           "machine learning", "机器学习", "深度学习", "deep learning", "神经网络",
           "copilot", "物联网", "语音识别", "计算机视觉", "computer vision",
           "robot", "robots", "robotics", "机器人", "具身", "multimodal", "多模态",
           "fine-tuning", "fine tuning", "微调", "inference", "推理优化", "训练"],
    "Agent": ["agent", "agents", "agentic", "智能体", "mcp", "tool use", "工具调用",
              "multi-agent", "多智能体", "swarm", "harness", "subagent", "subagents",
              "langgraph", "langchain", "agent memory", "智能体记忆"],
    "RAG": ["rag", "检索增强", "向量", "embedding", "embeddings", "知识库",
            "vector database", "向量数据库", "retrieval"],
    "Python": ["python", "fastapi", "django", "flask", "pytorch", "numpy", "pandas"],
    "Frontend": ["react", "vue", "next.js", "前端", "typescript", "javascript",
                 "web development", "html", "css", "客户端", "webpage", "浏览器"],
    "Backend": ["后端", "api", "apis", "数据库", "postgres", "redis", "docker",
                "serverless", "lambda", "微服务", "microservices", "rust", "php",
                "golang", "pprof", "mqtt",
                "golang", "node.js", "后端开发", "服务端"],
    "Video": ["视频", "短视频", "抖音", "bilibili", "youtube", "字幕", "影视", "电影"],
    "Paper": ["论文", "arxiv", "paper", "papers", "研究", "neurips", "icml", "iclr"],
    "Project": ["开源", "github", "项目", "仓库", "star", "stars", "hackathon", "开源项目"],
    "Data": ["数据分析", "sql", "sqlite", "pandas", "etl", "data engineering", "数据工程",
             "数据集", "dataset", "data pipeline", "数据管道", "bigquery", "spark"],
    "DevOps": ["devops", "kubernetes", "k8s", "ci/cd", "部署", "运维", "linux",
               "deployment", "deploy", "容器", "虚拟机", "virtual machine", "服务器",
               "s3", "cloud", "云原生", "tpu", "gpu 集群"],
    "Security": ["安全", "security", "漏洞", "加密", "oauth", "鉴权", "渗透",
                 "privacy", "隐私", "cybersecurity", "网络安全", "zero trust",
                 "encryption", "authentication", "sandbox", "沙箱"],
    "Mobile": ["移动", "android", "ios", "flutter", "小程序", "app 开发",
               "iphone", "mobile", "可穿戴", "wearable", "tesla", "移动端"],
    "Math": ["数学", "算法", "algorithm", "概率", "线性代数", "统计", "mathematics"],
    "English": ["英语", "english", "口语", "听力", "单词", "hiragana", "katakana", "jlpt", "日语"],
    "Career": ["面试", "求职", "简历", "职业", "职场", "career", "数字游民",
               "远程办公", "remote work", "hiring", "招聘"],
    "Course": ["课程", "教程", "tutorial", "tutorials", "course", "courses", "入门", "学习路线"],
    "Discussion": ["讨论", "热议", "ask hn", "show hn", "社区", "怎么看", "如何看待"],
    "Java": ["java", "spring boot", "spring ai", "spring", "jvm", "微服务", "jdk", "zgc"],
    "Prompt": ["prompt", "提示词", "few-shot", "提示工程", "prompting"],
    "Eval": ["评测", "evaluation", "benchmark", "langfuse", "回归", "trace 追踪",
             "evals", "observability", "可观测", "red teaming"],
    "MCP": ["mcp", "model context protocol"],
    "LLM": ["llm", "llms", "大模型", "large language model", "模型发布", "开源权重",
            "claude", "gemini", "chatgpt", "llama", "qwen", "nemotron", "olmo",
            "deepseek", "opus", "sonnet", "haiku", "ollama", "openai", "anthropic",
            "token", "tokens", "context window", "上下文窗口"],
    "FDE": ["fde", "前沿部署", "forward deployed", "私有化部署", "客户交付"],
    "Job": ["招聘", "岗位", "hiring", "求职", "jd", "职位"],
    "Cert": ["证书", "认证", "certification", "考试", "备考"],
    "Tool": ["工具", "tool", "tools", "mcp server", "插件", "cli", "app", "widget", "tracker"],
    "Model": ["模型", "model", "models", "开源模型", "权重"],
}

# 来源先验：AI 实验室/框架官方博客的条目默认与 AI 相关（标题常不带 AI 字样，
# 如 Anthropic 的 sitemap slug 标题）；只补 AI 一类，不臆造更细技能。
PLATFORM_PRIORS: dict[str, list[str]] = {
    "Anthropic": ["AI"], "OpenAI": ["AI"], "Google DeepMind": ["AI"],
    "Google AI": ["AI"], "Google AI Blog": ["AI"], "Hugging Face": ["AI"],
    "LangChain": ["AI", "Agent"], "Meta AI": ["AI"],
    "Microsoft Research": ["AI"], "Product Hunt": ["Tool"],
    "V2EX": ["Discussion"], "V2EX 酷工作": ["Career"],
    "Hacker News": [], "少数派": [],
}
# 类型先验：条目类型本身就是分类证据（视频→Video 等分类兜底类）。
TYPE_PRIORS: dict[str, list[str]] = {
    "video": ["Video"], "paper": ["Paper"], "project": ["Project"],
    "course": ["Course"], "tool": ["Tool"], "job": ["Career"],
    "cert": ["Cert"],
}


def _keyword_pattern(word: str) -> re.Pattern | None:
    """纯英文关键词按词边界匹配，避免 ai 命中 said/email、rag 命中 storage；
    含中文的关键词按子串匹配（中文没有词边界）。"""
    if any(ord(ch) > 127 for ch in word):
        return None
    return re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")


_TAG_PATTERNS = {tag: [(w, _keyword_pattern(w)) for w in words]
                 for tag, words in TAG_KEYWORDS.items()}


def tag_text(text: str) -> list[str]:
    low = text.lower()
    return [tag for tag, pairs in _TAG_PATTERNS.items()
            if any(pat.search(low) if pat else w in low for w, pat in pairs)]


# 伞形技能：只在摘要里顺带提到时不该排在具体技能前面，
# 否则 Java 面试指南会因为摘要一句「AI 应用开发」被当成 AI 内容推荐。
_UMBRELLA_SKILLS = {"AI", "LLM"}
# 分类标签不是可学技能（v1.6 分类兜底类），在 skills 顺序里垫底，
# 不能因为标题有「面试」就把 Career 顶成主技能。
_CLASSIFICATION_TAGS = {"Project", "Paper", "Course", "Video",
                        "Tool", "Career", "Discussion"}


def _ordered_tags(item: LearningItem, preset_tags: set[str]) -> list[str]:
    """标签按证据强弱排序：标题命中/采集器预置的具体技能 > 标题伞形技能
    > 仅摘要命中的具体技能 > 仅摘要命中的伞形技能。
    同档看关键词在文本里首次出现的位置，越靠前越像主题。"""
    title_tags = set(tag_text(item.title))
    rule_order = {tag: idx for idx, tag in enumerate(TAG_KEYWORDS)}
    text = f"{item.title} {item.summary}".lower()

    def tier(tag: str) -> int:
        if tag in _CLASSIFICATION_TAGS:
            return 4
        strong = tag in title_tags or tag in preset_tags
        if strong:
            return 1 if tag in _UMBRELLA_SKILLS else 0
        return 3 if tag in _UMBRELLA_SKILLS else 2

    def first_pos(tag: str) -> int:
        positions = [text.find(word.lower()) for word in TAG_KEYWORDS.get(tag, [])]
        found = [pos for pos in positions if pos >= 0]
        return min(found) if found else -1

    return sorted(item.tags,
                  key=lambda t: (tier(t), first_pos(t), rule_order.get(t, 99), t))


def tag_item(item: LearningItem) -> LearningItem:
    """打标：关键词证据 + 来源/类型先验（v1.6 覆盖率修复）。

    先验只补分类级证据：AI 实验室博客→AI、视频→Video、工具→Tool、
    岗位→Career、V2EX 讨论→Discussion；细技能仍靠标题/摘要关键词，
    避免把无关内容硬标成可学技能。命中的先验记录在 extra.tag_priors，
    便于质量报告做精度抽查。
    """
    preset_tags = set(item.tags)
    found = tag_text(f"{item.title} {item.summary}")
    priors: list[str] = []
    for tag in PLATFORM_PRIORS.get(item.platform or "", []):
        if tag not in found:
            priors.append(f"platform:{tag}")
            found.append(tag)
    for tag in TYPE_PRIORS.get(item.item_type or "", []):
        if tag not in found:
            priors.append(f"type:{tag}")
            found.append(tag)
    item.tags = sorted(set(item.tags) | set(found))
    if priors:
        item.extra["tag_priors"] = priors
    from ..skills import derive_skills, extract_job_skills
    if item.item_type == "job" and not item.job_skills:
        item.job_skills = extract_job_skills(f"{item.title} {item.summary}")
    # skills 顺序即主技能顺序（推荐理由/路线主技能都看 skills[0]），
    # 必须按证据强弱排，不能按字母序让 AI 永远排第一。
    item.skills = derive_skills(_ordered_tags(item, preset_tags), item.job_skills)
    return item


def title_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.strip().lower(), b.strip().lower()).ratio()


def dedup_items(items: list[LearningItem], title_threshold: float = 0.88) -> list[LearningItem]:
    """去重：URL 相同直接去掉；标题高度相似也去掉，保留热度更高的一条。

    空标题/过短标题不做相似度去重（否则所有无标题条目会被误杀）；
    被去掉的重复条目若带收藏标记或额外标签，会合并到保留条目上。
    """
    kept: list[LearningItem] = []
    by_url: dict[str, LearningItem] = {}
    for item in sorted(items, key=lambda x: x.heat, reverse=True):
        url = normalize_url(item.url)
        duplicate = by_url.get(url) if url else None
        if duplicate is not None and item.item_type == "cert" and duplicate.item_type == "cert" \
                and item.extra.get("code") and duplicate.extra.get("code") \
                and item.extra["code"] != duplicate.extra["code"]:
            duplicate = None  # 同一颁发机构页面挂多张证书时按考试代码区分，不合并
        if duplicate is None and len(item.title.strip()) >= 4:
            duplicate = next(
                (k for k in kept if len(k.title.strip()) >= 4
                 and title_similarity(item.title, k.title) >= title_threshold), None)
        if duplicate is not None:
            # 同一 V2EX 帖子既被热门讨论源、又被酷工作岗位源抓到时，岗位版本胜出：
            # 否则国内岗位信号会被讨论条目吞掉，雷达地区拆分失效。
            if item.item_type == "job" and duplicate.item_type != "job":
                item.tags = sorted(set(item.tags) | set(duplicate.tags))
                item.heat = max(item.heat, duplicate.heat)
                if duplicate.extra.get("favorite") or duplicate.source == "favorites":
                    item.extra["favorite"] = True
                kept[kept.index(duplicate)] = item
                if url:
                    by_url[url] = item
                continue
            duplicate.tags = sorted(set(duplicate.tags) | set(item.tags))
            duplicate.heat = max(duplicate.heat, item.heat)
            if item.extra.get("favorite") or item.source == "favorites":
                duplicate.extra["favorite"] = True
            continue
        kept.append(item)
        if url:
            by_url[url] = item
    return kept


def _text(el, *names: str) -> str:
    for name in names:
        child = el.find(name)
        if child is not None and child.text:
            return child.text.strip()
    return ""


def _parse_date(text: str) -> str:
    if not text:
        return ""
    try:
        return parsedate_to_datetime(text).isoformat()
    except Exception:
        return text  # 已是 ISO 格式时原样保留


def _clean_html(text: str) -> str:
    """RSS description 常带 HTML 标签，转成纯文本再展示/摘要。"""
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def parse_feed(xml_text: str, source: str = "rss", platform: str = "",
               source_type: str = "article", item_type: str = "") -> list[LearningItem]:
    # 拒绝带实体声明的 XML，防止实体膨胀（billion laughs）类攻击；
    # 正常 RSS/Atom 不需要自定义实体。
    if "<!ENTITY" in xml_text.upper():
        raise ValueError("拒绝解析带 ENTITY 声明的订阅源 XML")
    root = ET.fromstring(xml_text)
    items: list[LearningItem] = []
    # RSS 2.0: channel/item
    for node in root.iter("item"):
        link = _text(node, "link")
        if not link:  # 有些源只有 guid 是链接
            guid = _text(node, "guid")
            link = guid if is_safe_http_url(guid) else ""
        items.append(LearningItem(
            title=_clean_html(_text(node, "title")),
            url=link,
            source=source,
            source_type=source_type,
            summary=_clean_html(_text(node, "description", "summary")),
            published_at=_parse_date(_text(node, "pubDate", "date")),
            platform=platform, item_type=item_type,
        ))
    # Atom: entry（带命名空间时用通配）
    if not items:
        for node in root.iter():
            if node.tag.endswith("}entry") or node.tag == "entry":
                title = summary = published = link = ""
                for child in node:
                    tag = child.tag.rsplit("}", 1)[-1]
                    if tag == "title":
                        title = (child.text or "").strip()
                    elif tag in ("summary", "content"):
                        summary = (child.text or "").strip()
                    elif tag in ("published", "updated"):
                        published = (child.text or "").strip()
                    elif tag == "link" and child.get("href"):
                        # 优先 rel=alternate（正文链接），不要 rel=self（订阅源自身）
                        if child.get("rel") in (None, "alternate") or not link:
                            link = child.get("href", "")
                items.append(LearningItem(title=_clean_html(title), url=link, source=source,
                                           source_type=source_type, summary=_clean_html(summary),
                                           published_at=published,
                                           platform=platform, item_type=item_type))
    return [tag_item(i) for i in items if i.title]


def parse_sitemap_news(xml_text: str, source: str = "rss", platform: str = "",
                       path_contains: str = "/news/", limit: int = 20) -> list[LearningItem]:
    """解析 sitemap.xml 的新闻增量（Anthropic 无 RSS 时的官方替代路线）。

    只取路径含 path_contains 的 URL，标题由 slug 人类化，日期取 lastmod。
    """
    if "<!ENTITY" in xml_text.upper():
        raise ValueError("拒绝解析带 ENTITY 声明的 XML")
    root = ET.fromstring(xml_text)
    rows = []
    for node in root.iter():
        if not node.tag.endswith("}url") and node.tag != "url":
            continue
        loc = lastmod = ""
        for child in node:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "loc":
                loc = (child.text or "").strip()
            elif tag == "lastmod":
                lastmod = (child.text or "").strip()
        if loc and path_contains in loc and is_safe_http_url(loc):
            slug = loc.rstrip("/").rsplit("/", 1)[-1]
            title = re.sub(r"[-_]+", " ", slug).strip().title() or loc
            rows.append((lastmod, LearningItem(
                title=f"{platform or source}: {title}", url=loc, source=source,
                source_type="article", published_at=lastmod,
                platform=platform, extra={"via": "sitemap"})))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [tag_item(item) for _, item in rows[:max(1, int(limit))]]


def fetch_feed(url: str, timeout: int = 15, platform: str = "", kind: str = "rss",
               source: str = "") -> list[LearningItem]:
    # http_client 校验协议（拒绝 file:// 等）、限制响应大小、瞬时失败重试一次
    text = fetch_text(url, headers={"User-Agent": "LearningRouter/1.0 (+rss reader)"},
                      timeout=timeout)
    src = source or url
    if kind == "sitemap":
        items = parse_sitemap_news(text, source=src, platform=platform)
    else:
        items = parse_feed(text, source=src, platform=platform)
    # 每源只保留最新 30 条：部分官方 feed 返回全量历史（OpenAI 1459 条/HF 937 条），
    # 不截断会让去重的标题相似度两两比对变成 O(n²) 拖死整轮采集
    items.sort(key=lambda i: i.published_at or "", reverse=True)
    return items[:30]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSS 聚合：解析、去重、打标")
    parser.add_argument("--file", help="本地 RSS/Atom XML 文件")
    parser.add_argument("--url", help="RSS 地址（联网）")
    args = parser.parse_args(argv)
    if args.url:
        items = fetch_feed(args.url)
    elif args.file:
        items = parse_feed(Path(args.file).read_text(encoding="utf-8"), source=args.file)
    else:
        sample = Path(__file__).resolve().parents[2] / "sample_data" / "sample_rss.xml"
        items = parse_feed(sample.read_text(encoding="utf-8"), source="sample_rss")
    items = dedup_items(items)
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
