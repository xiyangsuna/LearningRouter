"""数据可移植性：OPML 订阅导入/导出、浏览器书签 HTML 导入/导出、CSV 导出。

对标 FreshRSS / Miniflux（OPML 是订阅迁移的通用格式）与
Karakeep / Chrome / Pocket（Netscape 书签 HTML 是收藏迁移的通用格式）：
用户的订阅和收藏不该被锁在本项目里，进得来也要出得去。
只用标准库；只接受 http/https 链接，拒绝带 ENTITY 声明的 XML。
"""
from __future__ import annotations

import csv
import html as html_lib
import io
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from .models import is_safe_http_url, normalize_url


def parse_opml(text: str) -> list[dict]:
    """解析 OPML，返回 [{title, xml_url, html_url, category}]，按 xml_url 去重。

    兼容 FreshRSS / Miniflux / Feedly 导出的 OPML：文件夹 outline 的
    text/title 作为 category，订阅 outline 取 xmlUrl（也兼容 xmlurl）。
    """
    if "<!ENTITY" in text.upper():
        raise ValueError("拒绝解析带 ENTITY 声明的 OPML 文件")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"OPML 不是合法 XML：{exc}。请确认这是阅读器导出的 .opml 文件") from exc
    feeds: list[dict] = []
    seen: set[str] = set()

    def walk(elem, category: str = "") -> None:
        for child in elem:
            if child.tag.rsplit("}", 1)[-1].lower() != "outline":
                walk(child, category)
                continue
            attrs = {k.lower(): (v or "").strip() for k, v in child.attrib.items()}
            xml_url = attrs.get("xmlurl", "")
            title = attrs.get("title") or attrs.get("text") or xml_url
            if xml_url:
                if is_safe_http_url(xml_url):
                    key = normalize_url(xml_url)
                    if key not in seen:
                        seen.add(key)
                        feeds.append({"title": title, "xml_url": xml_url,
                                      "html_url": attrs.get("htmlurl", ""),
                                      "category": category})
            else:  # 文件夹节点
                walk(child, title or category)

    walk(root)
    return feeds


def render_opml(feeds: list) -> str:
    """把订阅列表渲染成 OPML 2.0。feeds 元素可为 URL 字符串或 parse_opml 的 dict。"""
    rows = []
    for feed in feeds or []:
        if isinstance(feed, str):
            feed = {"title": feed, "xml_url": feed, "html_url": "", "category": ""}
        xml_url = str(feed.get("xml_url") or feed.get("xmlUrl") or "").strip()
        if not is_safe_http_url(xml_url):
            continue
        title = html_lib.escape(str(feed.get("title") or xml_url), quote=True)
        html_url = str(feed.get("html_url") or "").strip()
        html_attr = (f' htmlUrl="{html_lib.escape(html_url, quote=True)}"'
                     if is_safe_http_url(html_url) else "")
        rows.append(f'    <outline type="rss" text="{title}" title="{title}" '
                    f'xmlUrl="{html_lib.escape(xml_url, quote=True)}"{html_attr}/>')
    body = "\n".join(rows) if rows else "    <!-- 暂无订阅：在 config.json 的 sources.rss.feeds 里添加，或用 import-opml 导入 -->"
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<opml version="2.0">\n  <head>\n'
            '    <title>LearningRouter 订阅</title>\n  </head>\n  <body>\n'
            f"{body}\n  </body>\n</opml>\n")


class _BookmarkParser(HTMLParser):
    """解析 Netscape 书签 HTML（Chrome/Firefox/Pocket/Karakeep 导出格式）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._href = ""
        self._tags = ""
        self._text: list[str] = []
        self._in_a = False

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            attr = {k.lower(): (v or "") for k, v in attrs}
            self._href = attr.get("href", "").strip()
            self._tags = attr.get("tags", "")
            self._text = []
            self._in_a = True

    def handle_data(self, data):
        if self._in_a:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._in_a:
            self._in_a = False
            title = " ".join("".join(self._text).split())
            if is_safe_http_url(self._href):
                tags = [t.strip() for t in self._tags.replace(";", ",").split(",") if t.strip()]
                self.rows.append({"url": self._href, "title": title or self._href,
                                  "summary": "", "tags": tags, "note": ""})


def parse_bookmarks_html(text: str) -> list[dict]:
    """解析浏览器/Pocket 导出的书签 HTML，返回收藏行（url/title/tags），按 URL 去重。"""
    parser = _BookmarkParser()
    parser.feed(text or "")
    seen: set[str] = set()
    rows = []
    for row in parser.rows:
        key = normalize_url(row["url"])
        if key not in seen:
            seen.add(key)
            rows.append(row)
    return rows


def render_bookmarks_html(items: list) -> str:
    """把条目导出为 Netscape 书签 HTML，可导入 Chrome/Firefox/Karakeep 等。"""
    lines = ["<!DOCTYPE NETSCAPE-Bookmark-file-1>",
             '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
             "<TITLE>LearningRouter 收藏导出</TITLE>",
             "<H1>LearningRouter 收藏导出</H1>", "<DL><p>"]
    for item in items or []:
        url = getattr(item, "url", "") or (item.get("url", "") if isinstance(item, dict) else "")
        if not is_safe_http_url(url):
            continue
        title = getattr(item, "title", "") or (item.get("title", "") if isinstance(item, dict) else "")
        tags = getattr(item, "tags", []) or (item.get("tags", []) if isinstance(item, dict) else [])
        tag_attr = f' TAGS="{html_lib.escape(",".join(tags), quote=True)}"' if tags else ""
        lines.append(f'    <DT><A HREF="{html_lib.escape(url, quote=True)}"{tag_attr}>'
                     f"{html_lib.escape(str(title or url))}</A>")
    lines.append("</DL><p>")
    return "\n".join(lines) + "\n"


def render_csv(items: list) -> str:
    """把条目导出为 CSV（url,title,summary,tags,source,published_at），tags 用 ; 分隔。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["url", "title", "summary", "tags", "source", "published_at"])
    for item in items or []:
        get = (lambda k: item.get(k, "")) if isinstance(item, dict) else \
            (lambda k: getattr(item, k, ""))
        tags = get("tags") or []
        writer.writerow([get("url"), get("title"), get("summary"),
                         ";".join(tags) if isinstance(tags, list) else str(tags),
                         get("source"), get("published_at")])
    return buf.getvalue()
