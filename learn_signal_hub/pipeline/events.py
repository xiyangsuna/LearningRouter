"""跨平台同一事件聚合：SimHash + 实体键（模型/repo/版本）。

保守策略：跨来源合并必须有共同实体键，且版本一致（不同版本不合并）；
不同实体即使标题相似也绝不合并。原始条目保留，事件只是展示层分组。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from ..models import normalize_url, safe_float
from .recommend import _parse_dt, item_view

_STOP = {"the", "a", "an", "of", "to", "for", "with", "and", "in", "on", "is",
         "发布", "推出", "更新", "上线", "正式", "宣布", "重磅"}
_ENTITY_ALIASES = {
    "gpt": "gpt", "chatgpt": "gpt", "claude": "claude", "llama": "llama",
    "qwen": "qwen", "deepseek": "deepseek", "gemini": "gemini",
    "langgraph": "langgraph", "langchain": "langchain", "vllm": "vllm",
    "ollama": "ollama", "hermes-agent": "hermes-agent", "hermes agent": "hermes-agent",
    "openai": "openai", "anthropic": "anthropic", "mistral": "mistral",
    "gemma": "gemma", "phi": "phi", "kimi": "kimi", "glm": "glm",
}
_VERSION_RE = re.compile(r"(?<![0-9])v?(\d+\.\d+(?:\.\d+)?)(?![0-9])", re.I)
_REPO_RE = re.compile(r"\b([a-z0-9_.-]+/[a-z0-9_.-]+)\b", re.I)


def normalize_title_tokens(title: str, summary: str = "") -> list[str]:
    text = f"{title or ''} {summary or ''}".lower()
    tokens: list[str] = []
    stems = {"released": "release", "releases": "release",
             "launched": "launch", "launches": "launch",
             "models": "model", "announced": "announce",
             "announces": "announce", "updates": "update",
             "updated": "update"}
    for token in re.findall(r"[a-z0-9][a-z0-9_.-]{1,}", text):
        token = stems.get(token.strip(".-_"), token.strip(".-_"))
        if not token or token in _STOP:
            continue
        # Qwen3-32B 与 Qwen3 32B 是同一型号写法：含数字的连字符 token 拆开比对
        if "-" in token and any(ch.isdigit() for ch in token):
            tokens.extend(part for part in token.split("-") if part)
        else:
            tokens.append(token)
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


def simhash64(tokens: list[str]) -> int:
    weights = [0] * 64
    for token in tokens or []:
        digest = int.from_bytes(hashlib.md5(token.encode("utf-8")).digest()[:8], "big")
        for bit in range(64):
            weights[bit] += 1 if (digest >> bit) & 1 else -1
    value = 0
    for bit, weight in enumerate(weights):
        if weight > 0:
            value |= 1 << bit
    return value


def hamming(a: int, b: int) -> int:
    return bin(int(a) ^ int(b)).count("1")


def jaccard(a: list[str], b: list[str]) -> float:
    left, right = set(a), set(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def extract_entities(view: dict) -> set[str]:
    extra = view.get("extra") or {}
    text = f"{view.get('title', '')} {view.get('summary', '')}".lower()
    entities: set[str] = set()
    for key in ("repo", "model_id", "model", "full_name"):
        value = str(extra.get(key) or "").strip().lower()
        if value:
            entities.add(value)
    # URL 只认 GitHub/HF 的 owner/repo 路径，避免 example.com/qwen3 这类
    # 域名碎片污染实体集、误挡同一事件合并。
    url = str(view.get("url") or "")
    url_match = re.search(r"(?:github\.com|huggingface\.co)/([a-z0-9_.-]+/[a-z0-9_.-]+)", url, re.I)
    if url_match:
        entities.add(url_match.group(1).lower())
    for repo in _REPO_RE.findall(text):
        if "/" in repo and not repo.startswith("http") and "." not in repo.split("/")[0]:
            entities.add(repo)
    for alias, canonical in _ENTITY_ALIASES.items():
        match = re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(\d+(?:\.\d+)?)?(?![a-z])", text)
        if match:
            generation = match.group(1)
            entities.add(f"{canonical}@{generation}" if generation else canonical)
    version = _VERSION_RE.search(text)
    if version and entities:
        return {entity if "@" in entity else f"{entity}@{version.group(1)}"
                for entity in entities}
    return entities


def _representative_key(view: dict):
    source_priority = {"github_releases": 0, "github": 1, "huggingface": 2,
                       "rss": 3, "hackernews": 4, "v2ex": 5}
    return (source_priority.get(view.get("source", ""), 6),
            -safe_float(view.get("score")), -safe_float(view.get("heat")),
            -len(view.get("title", "")), view.get("title", ""), view.get("id", ""))


def _within_window(a: dict, b: dict, days: int = 14) -> bool:
    da, db = _parse_dt(a.get("published_at")), _parse_dt(b.get("published_at"))
    if da is None or db is None:
        return True
    return abs((da - db).total_seconds()) <= days * 86400


def cluster_events(items, state_map=None) -> tuple[list[dict], dict]:
    """返回 (事件列表, {item_id: event_id})。单条事件也保留，展示层只合并 count>=2。"""
    views = [item_view(i, state_map) for i in (items or [])]
    prepared = []
    for view in views:
        tokens = normalize_title_tokens(view["title"], view["summary"])
        prepared.append({**view, "_tokens": tokens, "_simhash": simhash64(tokens),
                         "_entities": extract_entities(view)})
    parent = list(range(len(prepared)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(len(prepared)):
        for j in range(i + 1, len(prepared)):
            a, b = prepared[i], prepared[j]
            if normalize_url(a["url"]) and normalize_url(a["url"]) == normalize_url(b["url"]):
                union(i, j)
                continue
            ea, eb = a["_entities"], b["_entities"]
            if ea and eb and not (ea & eb):
                continue  # 不同实体绝不合并（误合并防线）
            if not (ea & eb):
                continue  # 跨来源合并必须有共同实体
            if not _within_window(a, b):
                continue
            if hamming(a["_simhash"], b["_simhash"]) <= 3 or jaccard(a["_tokens"], b["_tokens"]) >= 0.45:
                union(i, j)
    groups: dict[int, list[dict]] = {}
    for idx, view in enumerate(prepared):
        groups.setdefault(find(idx), []).append(view)
    events: list[dict] = []
    item_event: dict[str, str] = {}
    for group in groups.values():
        representative = sorted(group, key=_representative_key)[0]
        entities = sorted(set().union(*(g["_entities"] for g in group))) if group else []
        dates = sorted(g["published_at"] for g in group if g.get("published_at"))
        event_id = "evt:" + hashlib.sha1(
            "|".join(sorted(g["id"] for g in group)).encode("utf-8")).hexdigest()[:12]
        events.append({
            "id": event_id,
            "title": representative["title"],
            "entity": entities[0] if entities else "",
            "entities": entities,
            "item_ids": [g["id"] for g in group],
            "representative_id": representative["id"],
            "sources": sorted({g["source"] for g in group}),
            "platforms": sorted({g["platform"] for g in group}),
            "item_types": sorted({g["item_type"] for g in group}),
            "count": len(group),
            "first_published_at": dates[0] if dates else "",
            "last_published_at": dates[-1] if dates else "",
            "summary": representative.get("summary", ""),
        })
        for g in group:
            item_event[g["id"]] = event_id
    events.sort(key=lambda e: (-e["count"], e["title"], e["id"]))
    return events, item_event


def event_metrics(items, events: list[dict] | None = None) -> dict:
    total = len(items or [])
    if events is None:
        events, _ = cluster_events(items)
    clusters = [e for e in events if e["count"] >= 2]
    clustered = sum(e["count"] for e in clusters)
    return {
        "total_items": total,
        "events": len(events),
        "clusters": len(clusters),
        "clustered_items": clustered,
        "largest_cluster": max((e["count"] for e in events), default=0),
        "merge_rate": round(clustered / total, 3) if total else 0.0,
        "merged_away": total - len(events),
    }
