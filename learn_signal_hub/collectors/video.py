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
import urllib.request
from pathlib import Path

from ..models import LearningItem
from .rss_aggregator import tag_item

ROOT = Path(__file__).resolve().parents[2]
UA = "LearningRouter/1.0 (personal learning aggregator)"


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
            heat=float(video.get("play") or 0),
            extra={"bvid": bvid, "platform": "bilibili",
                   "duration": video.get("duration", "")})
        items.append(tag_item(item))
    return [i for i in items if i.title and i.url]


def fetch_youtube(query: str, max_results: int = 10, timeout: int = 15) -> list[LearningItem]:
    key = os.environ.get("YOUTUBE_API_KEY", "")
    if not key:
        raise RuntimeError("未设置 YOUTUBE_API_KEY 环境变量")
    q = urllib.parse.urlencode({"part": "snippet", "type": "video", "q": query,
                                "maxResults": max_results, "key": key})
    req = urllib.request.Request(
        f"https://www.googleapis.com/youtube/v3/search?{q}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return parse_youtube_search(json.loads(resp.read().decode("utf-8")))


def fetch_bilibili(query: str, timeout: int = 15) -> list[LearningItem]:
    q = urllib.parse.urlencode({"keyword": query})
    req = urllib.request.Request(
        f"https://api.bilibili.com/x/web-interface/search/all/v2?{q}",
        headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return parse_bilibili_search(json.loads(resp.read().decode("utf-8")))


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


def fetch_video(query: str = "AI Agent 教程", max_results: int = 10) -> list[LearningItem]:
    items: list[LearningItem] = []
    errors = []
    for fetch in (lambda: fetch_youtube(query, max_results), lambda: fetch_bilibili(query)):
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
