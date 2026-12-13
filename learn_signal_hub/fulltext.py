"""全文抓取与正文提取（v1.6，ROADMAP P2#1）+ 摘要回填。

原则（与项目采集原则一致）：
- 只抓公开页面，遵守 robots.txt（逐域缓存、礼貌间隔）；
- 全文只存本地 SQLite 供个人阅读/搜索，公网静态站不分发全文，
  只显示摘要摘录 + 原文链接；
- 提取器纯标准库 html.parser：剥离 nav/ads/scripts，按文本密度选正文容器，
  保留标题/段落/列表/代码块结构；
- 摘要回填：meta description（description/og/twitter）优先，
  其次正文首段；失败如实记录状态与原因，不编造摘要。
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.robotparser
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .http_client import fetch_bytes
from .models import is_safe_http_url

USER_AGENT = "LearningRouter/1.6 (+personal learning reader; respects robots.txt)"
ARTICLE_TYPES = ("news", "paper", "project", "tool", "video")
_SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "form", "button",
              "nav", "header", "footer", "aside", "select", "textarea", "input",
              "img", "video", "audio", "canvas", "map", "object", "embed"}
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "pre",
               "blockquote", "td", "th", "figcaption", "dd", "dt"}
_CONTAINER_TAGS = {"article", "main", "section", "div", "body"}
_NOISE_HINTS = ("nav", "menu", "sidebar", "footer", "header", "cookie",
                "popup", "banner", "advert", "ads", "share", "social",
                "related", "comment", "newsletter", "subscribe", "breadcrumb")
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
              "link", "meta", "param", "source", "track", "wbr"}


# ---------- robots / 礼貌抓取 ----------

class PoliteFetcher:
    """带 robots 检查与逐域限速的抓取器；fetcher 可注入便于离线测试。"""

    def __init__(self, fetcher=None, min_interval: float = 1.0,
                 timeout: int = 12, respect_robots: bool = True,
                 clock=time.monotonic, sleep=time.sleep):
        self._fetcher = fetcher or self._default_fetch
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = timeout
        self.respect_robots = respect_robots
        self._clock = clock
        self._sleep = sleep
        self._last_fetch: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.cache: dict[str, dict] = {}

    def _default_fetch(self, url: str) -> tuple[int, str]:
        try:
            body = fetch_bytes(url, timeout=self.timeout, max_bytes=3 * 1024 * 1024,
                               headers={"User-Agent": USER_AGENT,
                                        "Accept": "text/html,application/xhtml+xml"})
        except urllib.error.HTTPError as exc:
            return exc.code, ""
        return 200, body.decode("utf-8", "ignore")

    def _throttle(self, domain: str) -> None:
        last = self._last_fetch.get(domain)
        if last is not None and self.min_interval:
            wait = self.min_interval - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_fetch[domain] = self._clock()

    def robots_allows(self, url: str) -> tuple[bool, str]:
        """(允许, 说明)。robots.txt 取不到时按惯例允许，但如实标注。"""
        if not self.respect_robots:
            return True, "robots_disabled"
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        if domain not in self._robots:
            parser = urllib.robotparser.RobotFileParser()
            robots_url = f"{parsed.scheme}://{domain}/robots.txt"
            try:
                status, text = self._fetcher(robots_url)
                if status == 200 and text:
                    parser.parse(text.splitlines())
                    self._robots[domain] = parser
                else:
                    self._robots[domain] = None  # 无 robots.txt → 允许
            except Exception:
                self._robots[domain] = None
        parser = self._robots[domain]
        if parser is None:
            return True, "no_robots"
        allowed = parser.can_fetch(USER_AGENT, url) and parser.can_fetch("*", url)
        return allowed, "robots_ok" if allowed else "robots_disallowed"

    def fetch_html(self, url: str) -> dict:
        """抓取 HTML：{status, html, reason, http_status}，同 URL 结果缓存。"""
        url = str(url or "").strip()
        if url in self.cache:
            return self.cache[url]
        result = {"status": "failed", "html": "", "reason": "", "http_status": None}
        if not is_safe_http_url(url):
            result["reason"] = "unsafe_url"
            self.cache[url] = result
            return result
        allowed, why = self.robots_allows(url)
        if not allowed:
            result.update({"status": "robots", "reason": why})
            self.cache[url] = result
            return result
        domain = urlparse(url).netloc.lower()
        self._throttle(domain)
        try:
            status, text = self._fetcher(url)
            result["http_status"] = status
            if status == 200 and text:
                result.update({"status": "ok", "html": text, "reason": why})
            elif status == 200:
                result["reason"] = "empty_body"
            else:
                result.update({"status": "http_error", "reason": f"http_{status}"})
        except Exception as exc:  # 网络错误如实记录，不编造
            result["reason"] = f"fetch_error:{type(exc).__name__}"
        self.cache[url] = result
        return result


# ---------- HTML 解析：meta 摘要 + 正文提取 ----------

class _PageParser(HTMLParser):
    """收集 meta、标题与块级文本（带容器归属与链接密度）。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title = ""
        self._in_title = False
        self._skip_stack: list[str] = []  # 正在跳过的元素栈（按标签配对出栈）
        self._stack: list[dict] = []   # 容器栈 {tag, id, text_len, link_len, blocks[]}
        self._block: dict | None = None
        self._link_depth = 0
        self.blocks: list[dict] = []   # 全局块（容器路径、类型、文本、链接字数）
        self._container_seq = 0

    def handle_starttag(self, tag, attrs):
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (attr.get("name") or attr.get("property") or "").lower()
            if key and attr.get("content"):
                self.meta.setdefault(key, attr["content"].strip())
            return
        if tag == "title":
            self._in_title = True
            return
        hint = f"{attr.get('class', '')} {attr.get('id', '')}".lower()
        if self._skip_stack:
            # 跳过区内只追踪同名嵌套，保证出栈配对；空元素不入栈
            if tag == self._skip_stack[-1] and tag not in _VOID_TAGS:
                self._skip_stack.append(tag)
            return
        if tag in _SKIP_TAGS or any(h in hint for h in _NOISE_HINTS):
            if tag not in _VOID_TAGS:
                self._skip_stack.append(tag)
            return
        if tag == "a":
            self._link_depth += 1
        if tag in _CONTAINER_TAGS:
            self._container_seq += 1
            self._stack.append({"tag": tag, "id": self._container_seq,
                                "hint": hint, "depth": len(self._stack) + 1})
        if tag in _BLOCK_TAGS:
            self._block = {"type": tag, "parts": [], "link_chars": 0,
                           "containers": [dict(c) for c in self._stack]}

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
            return
        if self._skip_stack:
            if tag == self._skip_stack[-1]:
                self._skip_stack.pop()
            return
        if tag == "a":
            self._link_depth = max(0, self._link_depth - 1)
        if tag in _BLOCK_TAGS and self._block is not None and self._block["type"] == tag:
            text = re.sub(r"\s+", " ", "".join(self._block["parts"])).strip() \
                if tag != "pre" else "".join(self._block["parts"]).strip()
            if text:
                block = {"type": tag, "text": text,
                         "link_chars": self._block["link_chars"],
                         "containers": self._block["containers"]}
                self.blocks.append(block)
            self._block = None
        if tag in _CONTAINER_TAGS and self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip_stack or self._block is None:
            return
        self._block["parts"].append(data)
        if self._link_depth:
            self._block["link_chars"] += len(data.strip())


def _parse(html_text: str) -> _PageParser:
    parser = _PageParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        pass
    parser.title = re.sub(r"\s+", " ", parser.title).strip()
    return parser


def extract_meta_summary(html_text: str) -> tuple[str, str]:
    """meta 摘要：description → og:description → twitter:description。返回 (文本, 来源)。"""
    parser = _parse(html_text)
    for key in ("description", "og:description", "twitter:description"):
        text = re.sub(r"\s+", " ", parser.meta.get(key, "")).strip()
        if len(text) >= 20:
            return text[:400], f"meta:{key}"
    return "", ""


def extract_full_text(html_text: str) -> dict:
    """正文提取：按容器文本密度选正文区，保留标题/段落/列表/代码结构。

    返回 {title, text(markdown 风格纯文本), blocks, chars, paragraphs}。
    选容器：每个容器得分 = 块文本总字数 × (1 − 链接密度)，
    article/main 额外加权；无合格容器时退回全部块。
    """
    parser = _parse(html_text)
    blocks = parser.blocks
    if not blocks:
        return {"title": parser.title, "text": "", "blocks": [],
                "chars": 0, "paragraphs": 0, "status": "no_content"}
    # 容器得分：块文本字数 × (1 − 链接密度)；article/main 加权，
    # 嵌套越深越接近正文区（depth 小加成），避免选到含全站噪声的 body。
    scores: dict[int, float] = {}
    meta: dict[int, dict] = {}
    for block in blocks:
        chars = len(block["text"])
        density = block["link_chars"] / chars if chars else 1.0
        value = chars * max(0.0, 1.0 - density)
        for cont in block["containers"]:
            cid = cont["id"]
            meta[cid] = cont
            weight = 1.6 if cont["tag"] in ("article", "main") else 1.0
            scores[cid] = scores.get(cid, 0.0) + value * weight
    best_id, best_score = None, -1.0
    for cid, score in scores.items():
        depth = int(meta.get(cid, {}).get("depth") or 1)
        adjusted = score * (1.0 + 0.08 * depth)
        if adjusted > best_score:
            best_id, best_score = cid, adjusted
    chosen = [b for b in blocks
              if any(c["id"] == best_id for c in b["containers"])] if best_id else blocks
    # 链接密度过高的块（导航残留）丢弃；过短段落保留标题/列表
    kept = []
    for b in chosen:
        chars = len(b["text"])
        if chars and b["link_chars"] / chars > 0.6 and b["type"] == "p":
            continue
        if b["type"] == "p" and chars < 20:
            continue
        kept.append(b)
    if not kept:
        kept = [b for b in blocks if b["type"] in ("p", "h1", "h2", "h3")]
    lines: list[str] = []
    out_blocks: list[dict] = []
    paragraphs = 0
    for b in kept:
        text = b["text"]
        if b["type"] in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(b["type"][1])
            lines.append("#" * min(3, level) + " " + text)
            out_blocks.append({"type": "heading", "level": level, "text": text})
        elif b["type"] == "li":
            lines.append("- " + text)
            out_blocks.append({"type": "list_item", "text": text})
        elif b["type"] == "pre":
            lines.append("```\n" + text + "\n```")
            out_blocks.append({"type": "code", "text": text})
        elif b["type"] == "blockquote":
            lines.append("> " + text)
            out_blocks.append({"type": "quote", "text": text})
        else:
            lines.append(text)
            out_blocks.append({"type": "paragraph", "text": text})
            paragraphs += 1
        lines.append("")
    text_out = "\n".join(lines).strip()
    return {"title": parser.title, "text": text_out, "blocks": out_blocks,
            "chars": len(text_out), "paragraphs": paragraphs,
            "status": "ok" if text_out else "no_content"}


def first_paragraph_summary(html_text: str) -> tuple[str, str]:
    """正文首段摘要：第一个 ≥40 字的段落（截 400 字）。"""
    result = extract_full_text(html_text)
    for block in result["blocks"]:
        if block["type"] == "paragraph" and len(block["text"]) >= 40:
            return block["text"][:400], "first_paragraph"
    return "", ""


# ---------- 摘要回填 / 全文抓取编排 ----------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def backfill_summary(item, fetcher: PoliteFetcher) -> dict:
    """为一条无摘要条目回填摘要；结果写入 extra.summary_fetch 并返回记录。

    成功：summary 填 meta/首段；失败：summary 保持为空，记录状态与原因
    （robots/http_error/fetch_error/no_summary_found），质量口径算「有交代」。
    """
    record = {"status": "failed", "reason": "", "source": "", "at": _now()}
    fetched = fetcher.fetch_html(item.url)
    if fetched["status"] != "ok":
        record.update({"status": fetched["status"], "reason": fetched["reason"]})
        item.extra["summary_fetch"] = record
        return record
    summary, source = extract_meta_summary(fetched["html"])
    if not summary:
        summary, source = first_paragraph_summary(fetched["html"])
    if summary:
        item.summary = summary
        record.update({"status": "ok", "source": source})
    else:
        record.update({"status": "no_summary_found", "reason": "no_meta_or_paragraph"})
    item.extra["summary_fetch"] = record
    return record


def backfill_summaries(items, fetcher: PoliteFetcher | None = None,
                       cap: int = 150) -> dict:
    """批量回填无摘要条目（限量、逐域限速由 fetcher 负责）。"""
    fetcher = fetcher or PoliteFetcher()
    missing = [i for i in items or []
               if not str(getattr(i, "summary", "") or "").strip() and i.url]
    stats = {"missing_before": len(missing), "attempted": 0, "filled": 0,
             "robots": 0, "http_error": 0, "failed": 0, "no_summary_found": 0}
    for item in missing[:max(0, int(cap))]:
        stats["attempted"] += 1
        record = backfill_summary(item, fetcher)
        status = record["status"]
        if status == "ok":
            stats["filled"] += 1
        elif status in stats:
            stats[status] += 1
        else:
            stats["failed"] += 1
    return stats


def fetch_full_text(item, fetcher: PoliteFetcher | None = None) -> dict:
    """抓取并提取一条条目的全文（只返回结果，落库由 storage 负责）。"""
    fetcher = fetcher or PoliteFetcher()
    fetched = fetcher.fetch_html(item.url)
    if fetched["status"] != "ok":
        return {"status": fetched["status"], "reason": fetched["reason"],
                "text": "", "blocks": [], "chars": 0, "title": "",
                "fetched_at": _now()}
    extracted = extract_full_text(fetched["html"])
    return {**extracted, "reason": fetched["reason"], "fetched_at": _now(),
            "final_url": item.url}
