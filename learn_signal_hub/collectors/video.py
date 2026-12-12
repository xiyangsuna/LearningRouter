"""视频采集器：Bilibili / YouTube 只取元数据与字幕摘要入口，不下载、不搬运原视频。

- YouTube：官方 Data API v3 search，需要环境变量 YOUTUBE_API_KEY；无 key 时用离线样例。
- Bilibili：公开搜索接口的元数据（标题/作者/播放量）；接口不可用时用离线样例。
- 字幕：summarize_subtitle_text() 接收你合法取得的字幕文本并提炼要点，
  平台本身不抓取受版权保护的字幕文件。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.parse
from pathlib import Path

from ..http_client import fetch_bytes, fetch_text
from ..models import LearningItem, safe_float
from .rss_aggregator import parse_feed, tag_item

ROOT = Path(__file__).resolve().parents[2]
UA = "LearningRouter/1.0 (personal learning aggregator)"

# YouTube 频道 RSS（免 API key）：频道 ID 已逐个以 Feed 返回的频道名核对（2026-12-12）
DEFAULT_YOUTUBE_CHANNELS = [
    {"name": "OpenAI", "channel_id": "UCXZCJLdBC09xxGZ6gcdrc6A"},
    {"name": "Google DeepMind", "channel_id": "UCP7jMXSY2xbc3KCAE0MHQ-A"},
    {"name": "Two Minute Papers", "channel_id": "UCbfYPyITQ-7l4upoX8nvctg"},
    {"name": "Andrej Karpathy", "channel_id": "UCXUPKJO5MZQN11PqgIvyuvQ"},
    {"name": "LangChain", "channel_id": "UCC-lyoTfSrcJzA1ab3APAgw"},
    {"name": "Hugging Face", "channel_id": "UCHlNU7kIZhRgSbhHvFoy72w"},
    {"name": "Microsoft Developer", "channel_id": "UCsMica-v34Irf9KVTh6xx-g"},
    {"name": "SpringDeveloper", "channel_id": "UC7yfnfvEUlXUIfm8rGLwZdA"},
    {"name": "Fireship", "channel_id": "UCsBjURrPoezykLs9EqgamOA"},
]


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


def parse_youtube_search(data: dict) -> list[LearningItem]:
    items = []
    for entry in data.get("items", []):
        video_id = (entry.get("id") or {}).get("videoId", "")
        snippet = entry.get("snippet") or {}
        if not video_id:
            continue
        item = LearningItem(
            title=snippet.get("title", ""),
            url=f"https://www.youtube.com/watch?v={video_id}",
            source="youtube", source_type="video",
            summary=(snippet.get("description") or "")[:400],
            author=snippet.get("channelTitle", ""),
            published_at=snippet.get("publishedAt", ""), tags=["Video"],
            extra={"video_id": video_id, "platform": "youtube"})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def parse_bilibili_search(data: dict) -> list[LearningItem]:
    items = []
    results = ((data.get("data") or {}).get("result") or [])
    videos: list[dict] = []
    if isinstance(results, list):
        for block in results:
            if isinstance(block, dict) and block.get("result_type") == "video":
                videos = block.get("data") or []
            elif isinstance(block, dict) and block.get("bvid"):
                videos.append(block)
    for video in videos:
        bvid = video.get("bvid", "")
        item = LearningItem(
            title=_strip_html(video.get("title", "")),
            url=video.get("arcurl") or (f"https://www.bilibili.com/video/{bvid}" if bvid else ""),
            source="bilibili", source_type="video",
            summary=_strip_html(video.get("description", ""))[:400],
            author=video.get("author", ""), tags=["Video"],
            heat=safe_float(video.get("play")),
            extra={"bvid": bvid, "platform": "bilibili",
                   "duration": video.get("duration", "")})
        items.append(tag_item(item))
    return [i for i in items if i.title and i.url]


def fetch_youtube(query: str, max_results: int = 10, timeout: int = 15) -> list[LearningItem]:
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if not key:
        raise RuntimeError("未设置 YOUTUBE_API_KEY 环境变量")
    max_results = max(1, min(50, int(max_results)))
    q = urllib.parse.urlencode({"part": "snippet", "type": "video", "q": query,
                                "maxResults": max_results, "key": key})
    body = fetch_bytes(f"https://www.googleapis.com/youtube/v3/search?{q}",
                       timeout=timeout, headers={"User-Agent": UA})
    return parse_youtube_search(json.loads(body.decode("utf-8")))


def fetch_bilibili(query: str, timeout: int = 15) -> list[LearningItem]:
    q = urllib.parse.urlencode({"keyword": query})
    body = fetch_bytes(f"https://api.bilibili.com/x/web-interface/search/all/v2?{q}",
                       timeout=timeout,
                       headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/"})
    return parse_bilibili_search(json.loads(body.decode("utf-8")))


def summarize_subtitle_text(text: str, max_points: int = 5) -> dict:
    """把合法取得的字幕文本提炼成要点（规则版：按句切分取信息量高的句子）。"""
    sentences = [s.strip() for s in re.split(r"[。！？.!?\n]+", text or "") if len(s.strip()) >= 8]
    scored = sorted(sentences, key=lambda s: len(set(s)), reverse=True)
    points = scored[:max_points]
    return {"one_liner": sentences[0] if sentences else "",
            "key_points": points, "sentence_count": len(sentences)}


def sample_items() -> list[LearningItem]:
    sample = ROOT / "sample_data" / "sample_video.json"
    if not sample.exists():
        return []
    data = json.loads(sample.read_text(encoding="utf-8"))
    return parse_youtube_search(data.get("youtube", {})) + parse_bilibili_search(data.get("bilibili", {}))


def fetch_youtube_rss(channels: list[dict] | None = None, per_channel: int = 3,
                      timeout: int = 15) -> list[LearningItem]:
    """YouTube 频道 RSS：官方 Feed，免 API key；单频道失败不影响其他。"""
    items: list[LearningItem] = []
    errors = []
    for ch in channels or DEFAULT_YOUTUBE_CHANNELS:
        cid = ch.get("channel_id") or ""
        if not cid:
            continue
        try:
            text = fetch_text(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                              timeout=timeout, headers={"User-Agent": UA})
            parsed = parse_feed(text, source="youtube", platform="YouTube",
                                source_type="video", item_type="video")
            for item in parsed[:max(1, int(per_channel))]:
                item.author = item.author or ch.get("name", "")
                item.extra.update({"channel": ch.get("name", ""), "channel_id": cid,
                                   "platform": "youtube", "via": "channel-rss"})
                if "Video" not in item.tags:
                    item.tags = sorted(set(item.tags) | {"Video"})
                items.append(item)
        except Exception as exc:
            errors.append(f"{ch.get('name', cid)}: {exc}")
    if not items:
        raise RuntimeError("；".join(errors) or "YouTube 频道 RSS 采集为空")
    return items


def fetch_video(query: str = "AI Agent 教程", max_results: int = 10,
                channels: list[dict] | None = None) -> list[LearningItem]:
    items: list[LearningItem] = []
    errors = []
    for fetch in (lambda: fetch_youtube_rss(channels),
                  lambda: fetch_youtube(query, max_results),
                  lambda: fetch_bilibili(query)):
        try:
            items += fetch()
        except Exception as exc:  # 单个平台失败不影响另一个
            errors.append(str(exc))
    if not items:
        raise RuntimeError("；".join(errors) or "视频元数据采集为空")
    return items


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="视频元数据采集（Bilibili/YouTube，不搬运原视频）")
    p.add_argument("--query", default="AI Agent 教程")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--subtitle-file", help="对本地字幕文本做摘要提炼")
    args = p.parse_args(argv)
    if args.subtitle_file:
        text = Path(args.subtitle_file).read_text(encoding="utf-8")
        print(json.dumps(summarize_subtitle_text(text), ensure_ascii=False, indent=2))
        return 0
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_video(args.query)
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    print(json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
