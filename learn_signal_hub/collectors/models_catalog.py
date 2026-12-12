"""模型目录采集器：OpenRouter 公开模型 API + Ollama 模型库。

两个子源（2026-12-12 实测）：
- OpenRouter GET https://openrouter.ai/api/v1/models（无需鉴权，466 个模型）：
  id / name / context_length / pricing(prompt,completion 每 token 美元) / created。
  产出结构化字段 price_*_per_1m（每百万 token 美元）、context_length。
- Ollama GET https://ollama.com/library（公开 HTML，170+ 模型卡片）：
  名称 / 描述 / 参数规模（8b/70b…）/ 拉取数（121.8M Pulls）。本地可跑=True。
只存目录元数据与官方链接，不下载权重、不搬运模型文件。
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ..http_client import fetch_bytes
from ..models import LearningItem, safe_float
from .rss_aggregator import tag_item

OPENROUTER_API = "https://openrouter.ai/api/v1/models"
OLLAMA_LIBRARY = "https://ollama.com/library"

SAMPLE_OPENROUTER = {"data": [{
    "id": "openai/gpt-6.3-astra", "name": "OpenAI: GPT-6.3 Astra",
    "description": "Frontier multimodal model with long context.",
    "context_length": 1050000, "created": 1796996550,
    "pricing": {"prompt": "0.000008", "completion": "0.00004"},
    "architecture": {"modality": "text+image->text"},
}, {
    "id": "meta-llama/llama-4-scout:free", "name": "Meta: Llama 4 Scout (free)",
    "description": "Open-weight MoE model, free tier on OpenRouter.",
    "context_length": 131072, "created": 1796000000,
    "pricing": {"prompt": "0", "completion": "0"},
    "architecture": {"modality": "text->text"},
}]}

SAMPLE_OLLAMA = """
<a href="/library/llama3.1" class="group w-full space-y-5">
  <span>llama3.1</span><p>Llama 3.1 is a state-of-the-art model from Meta.</p>
  <span>tools</span><span>8b</span><span>70b</span><span>405b</span>
  <span>121.8M &nbsp;Pulls</span>
</a>
<a href="/library/qwen3" class="group w-full space-y-5">
  <span>qwen3</span><p>Qwen3 is the latest generation of large language models.</p>
  <span>0.6b</span><span>4b</span><span>32b</span>
  <span>45.2M &nbsp;Pulls</span>
</a>"""


def _price_per_1m(value) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return round(price * 1_000_000, 4)


def parse_openrouter(data: dict, limit: int = 12) -> list[LearningItem]:
    """OpenRouter 模型目录：按创建时间新→旧取 limit 条（新模型即信号）。"""
    models = [m for m in (data or {}).get("data") or [] if isinstance(m, dict) and m.get("id")]
    models.sort(key=lambda m: safe_float(m.get("created")), reverse=True)
    items = []
    for m in models[:max(1, int(limit))]:
        mid = str(m["id"])
        pricing = m.get("pricing") or {}
        p_in, p_out = _price_per_1m(pricing.get("prompt")), _price_per_1m(pricing.get("completion"))
        ctx = int(safe_float(m.get("context_length")))
        created = safe_float(m.get("created"))
        published = (datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                     if created > 0 else "")
        price_text = ("免费" if p_in == 0 and p_out == 0 else
                      f"输入 ${p_in}/1M、输出 ${p_out}/1M" if p_in is not None else "价格见官网")
        item = LearningItem(
            title=f"{m.get('name') or mid}（OpenRouter 模型）",
            url=f"https://openrouter.ai/{mid}",
            source="models", source_type="model", platform="OpenRouter",
            summary=(f"OpenRouter 上架模型：上下文 {ctx:,} tokens，{price_text}。"
                     f"{str(m.get('description') or '')[:240]}"),
            author=mid.split("/")[0] if "/" in mid else "",
            tags=["Model", "LLM", "AI"], published_at=published,
            heat=50.0,
            extra={"model_kind": "openrouter", "model_id": mid,
                   "context_length": ctx,
                   "price_prompt_per_1m": p_in, "price_completion_per_1m": p_out,
                   "local_runnable": False,
                   "modality": (m.get("architecture") or {}).get("modality", "")})
        items.append(tag_item(item))
    return [i for i in items if i.title]


_PULL_MULT = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


def _parse_pulls(text: str) -> int:
    match = re.search(r"([\d,.]+)\s*([KMB])?\s*(?:&nbsp;|\s)*Pulls", text or "")
    if not match:
        return 0
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return 0
    return int(value * _PULL_MULT.get(match.group(2) or "", 1))


def parse_ollama_library(html_text: str, limit: int = 12) -> list[LearningItem]:
    """解析 Ollama 模型库卡片：名称/描述/参数规模/拉取数（按拉取数降序）。"""
    text = html_text or ""
    cards = []
    for match in re.finditer(r'href="/library/([a-z0-9._-]+)"', text):
        name = match.group(1)
        segment = text[match.start():match.start() + 2600]
        # 卡片以 Pulls 结尾：截到 Pulls 处，避免串到下一张卡的规模/拉取数
        pulls_match = re.search(r"[\d,.]+\s*[KMB]?\s*(?:&nbsp;|\s)*Pulls", segment)
        if pulls_match:
            segment = segment[:pulls_match.end() + 5]
        plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(segment))).strip()
        pulls = _parse_pulls(segment)
        # 规模只取 Pulls 之前的文本，避免把拉取数（如 121.8M）误当参数规模
        pulls_in_plain = re.search(r"[\d,.]+\s*[kmb]?\s*pulls", plain.lower())
        sizes_text = plain[:pulls_in_plain.start()] if pulls_in_plain else plain
        sizes = []
        for token in re.findall(r"\b(\d+(?:\.\d+)?[bmk])\b", sizes_text.lower()):
            if token not in sizes:
                sizes.append(token)
        desc = re.sub(r"^href=\"[^\"]*\"\s*class=\"[^\"]*\">\s*", "", plain)
        desc = desc[len(name):].strip() if desc.lower().startswith(name.lower()) else desc
        # 描述到第一个规模 token 或能力标签为止（其后是卡片元数据，不是描述）
        desc = re.split(r"\b\d+(?:\.\d+)?[bmk]\b|\b(?:tools|vision|embedding|cloud)\b",
                        desc, flags=re.I)[0].strip()
        cards.append((name, desc[:300], sizes[:5], pulls))
    # 同名模型只保留拉取数最高的一张卡（页面可能重复出现）
    best: dict[str, tuple] = {}
    for name, desc, sizes, pulls in cards:
        if name not in best or pulls > best[name][3]:
            best[name] = (name, desc, sizes, pulls)
    ranked = sorted(best.values(), key=lambda c: -c[3])[:max(1, int(limit))]
    items = []
    for name, desc, sizes, pulls in ranked:
        item = LearningItem(
            title=f"{name}（Ollama 本地模型）",
            url=f"https://ollama.com/library/{name}",
            source="models", source_type="model", platform="Ollama",
            summary=(f"Ollama 本地可跑模型：{desc} 规模 {'/'.join(sizes) or '见官网'}，"
                     f"拉取 {pulls:,} 次。"),
            tags=["Model", "LLM", "AI"], heat=float(pulls),
            extra={"model_kind": "ollama", "model_id": name,
                   "local_runnable": True, "sizes": sizes, "pulls": pulls})
        items.append(tag_item(item))
    return items


def fetch_models(openrouter_limit: int = 12, ollama_limit: int = 12,
                 timeout: int = 20) -> list[LearningItem]:
    """两子源并行语义：任一失败不影响另一；全失败才抛错走样例降级。"""
    items: list[LearningItem] = []
    errors = []
    try:
        body = fetch_bytes(OPENROUTER_API, timeout=timeout, max_bytes=8 * 1024 * 1024,
                           headers={"User-Agent": "LearningRouter/1.2"})
        items += parse_openrouter(json.loads(body.decode("utf-8")), openrouter_limit)
    except Exception as exc:
        errors.append(f"openrouter: {exc}")
    try:
        body = fetch_bytes(OLLAMA_LIBRARY, timeout=timeout, max_bytes=8 * 1024 * 1024,
                           headers={"User-Agent": "LearningRouter/1.2"})
        items += parse_ollama_library(body.decode("utf-8", "ignore"), ollama_limit)
    except Exception as exc:
        errors.append(f"ollama: {exc}")
    if not items:
        raise RuntimeError("；".join(errors) or "模型目录采集为空")
    return items


def sample_items() -> list[LearningItem]:
    return parse_openrouter(SAMPLE_OPENROUTER) + parse_ollama_library(SAMPLE_OLLAMA)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="模型目录采集（OpenRouter + Ollama）")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--output", help="把 JSON 写到文件")
    args = p.parse_args(argv)
    if args.sample:
        items = sample_items()
    else:
        try:
            items = fetch_models()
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
