"""配置加载：信息源 + 兴趣权重。只用 JSON，标准库可解析。

复制 config.example.json 为 config.json 后按需修改；不配置也能用默认值运行。
密钥不要写进配置文件：LLM / YouTube 等密钥只从环境变量读取。
"""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CONFIG: dict = {
    "interests": {"AI": 1.0, "Agent": 1.0, "RAG": 0.9, "Python": 0.8,
                  "Video": 0.6, "Project": 0.7, "Paper": 0.5},
    "sources": {
        "github": {"enabled": True, "query": "ai agent", "per_page": 20},
        "rss": {"enabled": True, "feeds": []},
        "arxiv": {"enabled": True, "query": "cat:cs.AI OR cat:cs.CL", "max_results": 10},
        "hackernews": {"enabled": True, "query": "AI agent", "hits_per_page": 20},
        "v2ex": {"enabled": True},
        "reddit": {"enabled": True, "subreddits": ["MachineLearning", "programming"], "limit": 15},
        "video": {"enabled": True, "query": "AI Agent 教程", "max_results": 10},
        "favorites": {"enabled": True, "file": "data/favorites.json"},
    },
    "database": "data/learning_router.db",
    "brief": {"top_n": 10},
}


def _merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None) -> dict:
    """加载配置：显式 path > 环境变量 LEARNING_ROUTER_CONFIG > ./config.json > 默认值。"""
    # 库层保持宽容：显式路径不存在时回退默认（CLI 层会对用户显式 --config 做人话报错）
    candidates = [path, os.environ.get("LEARNING_ROUTER_CONFIG"),
                  ROOT / "config.json", Path.cwd() / "config.json"]
    for cand in candidates:
        if cand and Path(cand).exists():
            try:
                data = json.loads(Path(cand).read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"配置文件不是合法 JSON：{cand}（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）。"
                    "对照 config.example.json 检查逗号和引号，或先移走该文件用内置默认运行。") from exc
            if not isinstance(data, dict):
                raise ValueError(f"配置文件顶层必须是 JSON 对象 {{...}}：{cand}")
            config = _merge(DEFAULT_CONFIG, data)
            # interests 是完整偏好表而非增量：用户写了就整体替换，
            # 这样删掉某个标签确实表示不再偏好它（与配置文档一致）。
            if "interests" in data:
                config["interests"] = data["interests"]
            return config
    return deepcopy(DEFAULT_CONFIG)


def interest_list(config: dict) -> list[str]:
    raw = config.get("interests") or {}
    return [str(k) for k in raw] if isinstance(raw, (dict, list)) else []


def interest_weights(config: dict) -> dict[str, float]:
    raw = config.get("interests") or {}
    if isinstance(raw, list):  # 兼容 ["AI", "Python"] 写法
        return {str(k): 1.0 for k in raw}
    weights: dict[str, float] = {}
    for key, value in raw.items():
        try:
            weights[str(key)] = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            continue  # 写错的权重忽略，不让整个程序崩
    return weights
