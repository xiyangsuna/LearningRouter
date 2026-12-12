"""Hugging Face 采集器：Daily Papers（论文）+ 模型趋势（工具/模型）。

官方公开 API，无需鉴权：
- GET https://huggingface.co/api/daily_papers
- GET https://huggingface.co/api/models?sort=trendingScore&direction=-1
联网失败或 --sample 时用离线样例（按真实 API 结构构造）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem, safe_float
from .rss_aggregator import tag_item

PAPERS_API = "https://huggingface.co/api/daily_papers"
MODELS_API = "https://huggingface.co/api/models"

SAMPLE_PAPERS = [{
    "paper": {"id": "2612.09231", "title": "OmniDiMM: Bridging 1D, 2D, and 3D with Any-to-Any Multimodal Modeling",
              "summary": "The physical world is spatially three-dimensional, yet existing large-scale multimodal models are often built mostly around 2D inputs. OmniDiMM unifies 1D, 2D and 3D multimodal modeling.",
              "authors": [{"name": "Jason Toskov"}], "upvotes": 42, "githubStars": 128,
              "publishedAt": "2026-12-05T00:00:00.000Z"},
    "publishedAt": "2026-12-04T19:00:00.000Z", "numComments": 6,
}]
SAMPLE_MODELS = [{
    "id": "Qwen/Qwen4-35B-A3B", "likes": 8738, "downloads": 269386, "trendingScore": 2646,
    "pipeline_tag": "image-text-to-text", "library_name": "transformers",
    "createdAt": "2026-12-03T02:45:46.000Z",
    "tags": ["transformers", "safetensors", "qwen4_moe", "license:apache-2.0"],
}]


def parse_daily_papers(data: list, limit: int = 10) -> list[LearningItem]:
    items = []
    for entry in (data or [])[:max(1, int(limit))]:
        paper = entry.get("paper") or {}
        pid = str(paper.get("id") or "")
        if not pid:
            continue
        authors = [a.get("name", "") for a in paper.get("authors") or [] if isinstance(a, dict)]
        item = LearningItem(
            title=paper.get("title") or entry.get("title") or "",
            url=f"https://huggingface.co/papers/{pid}",
            source="huggingface", source_type="paper", platform="Hugging Face",
            summary=(paper.get("summary") or entry.get("summary") or "")[:600],
            author=", ".join([a for a in authors if a][:3]),
            tags=["Paper", "AI"],
            published_at=entry.get("publishedAt") or paper.get("publishedAt") or "",
            heat=safe_float(paper.get("upvotes")) + safe_float(paper.get("githubStars")),
            extra={"arxiv_id": pid, "arxiv_url": f"https://arxiv.org/abs/{pid}",
                   "comments": entry.get("numComments", 0),
                   "github_repo": paper.get("githubRepo") or ""})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def parse_models(data: list, limit: int = 10) -> list[LearningItem]:
    items = []
    for model in (data or [])[:max(1, int(limit))]:
        mid = str(model.get("id") or model.get("modelId") or "")
        if not mid:
            continue
        pipeline = model.get("pipeline_tag") or ""
        item = LearningItem(
            title=f"{mid}（HF 趋势模型）",
            url=f"https://huggingface.co/{mid}",
            source="huggingface", source_type="model", platform="Hugging Face",
            summary=(f"Hugging Face 趋势模型：{pipeline or '未标注任务'}，"
                     f"点赞 {int(safe_float(model.get('likes')))}，"
                     f"下载 {int(safe_float(model.get('downloads')))}，"
                     f"趋势分 {safe_float(model.get('trendingScore')):g}。"),
            author=mid.split("/")[0] if "/" in mid else "",
            tags=["Model", "AI", "LLM"],
            published_at=model.get("createdAt") or "",
            heat=safe_float(model.get("likes")),
            extra={"model_id": mid, "likes": int(safe_float(model.get("likes"))),
                   "downloads": int(safe_float(model.get("downloads"))),
                   "trending_score": safe_float(model.get("trendingScore")),
                   "pipeline_tag": pipeline,
                   "library": model.get("library_name") or ""})
        items.append(tag_item(item))
    return [i for i in items if i.title]


def fetch_huggingface(papers_limit: int = 10, models_limit: int = 10,
                      timeout: int = 15) -> list[LearningItem]:
    headers = {"User-Agent": "LearningRouter/1.0"}
    items: list[LearningItem] = []
    errors = []
    try:
        body = fetch_bytes(f"{PAPERS_API}?limit={max(1, int(papers_limit))}",
                           timeout=timeout, headers=headers)
        items += parse_daily_papers(json.loads(body.decode("utf-8")), papers_limit)
    except Exception as exc:
        errors.append(f"daily_papers: {exc}")
    try:
        body = fetch_bytes(f"{MODELS_API}?sort=trendingScore&direction=-1&limit={max(1, int(models_limit))}",
                           timeout=timeout, headers=headers)
        items += parse_models(json.loads(body.decode("utf-8")), models_limit)
    except Exception as exc:
        errors.append(f"models: {exc}")
    if not items:
        raise RuntimeError("；".join(errors) or "Hugging Face 采集为空")
    return items


def sample_items() -> list[LearningItem]:
    return parse_daily_papers(SAMPLE_PAPERS) + parse_models(SAMPLE_MODELS)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Hugging Face 采集（Daily Papers + 模型趋势）")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_huggingface()
        except Exception as exc:
            print(f"# 联网采集失败，使用离线样例：{exc}")
            items = sample_items()
    text = json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"已写入 {args.output}，共 {len(items)} 条")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
