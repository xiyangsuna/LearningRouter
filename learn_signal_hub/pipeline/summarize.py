"""摘要提炼：规则版默认可用；配置 LLM 环境变量后自动升级，无 key 自动降级。

环境变量（密钥只放环境变量，不要写进代码/配置文件）：
- LEARNING_ROUTER_LLM_API_KEY 或 OPENAI_API_KEY
- LEARNING_ROUTER_LLM_BASE_URL（默认 https://api.openai.com/v1，兼容 OpenAI 接口的服务均可）
- LEARNING_ROUTER_LLM_MODEL（默认 gpt-4o-mini）
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlparse

from ..http_client import fetch_bytes
from ..models import LearningItem, safe_float

DIFFICULTY_HINTS = {
    "入门": ["入门", "beginner", "getting started", "教程", "tutorial", "基础"],
    "进阶": ["实战", "advanced", "深入", "架构", "原理", "production"],
    "高级": ["论文", "paper", "arxiv", "研究", "research", "证明"],
}
PREREQUISITES = {
    "AI": "了解大模型基本概念", "Agent": "会调用 LLM API、理解工具调用",
    "RAG": "了解 embedding 和向量检索", "Python": "Python 基础语法",
    "Frontend": "HTML/CSS/JS 基础", "Backend": "HTTP 与数据库基础",
    "Paper": "能读英文论文摘要", "Video": "无特殊前置",
}


def classify_difficulty(item: LearningItem) -> str:
    text = f"{item.title} {item.summary}".lower()
    if item.source_type == "paper":
        return "高级"
    for level in ("高级", "进阶", "入门"):
        if any(h in text for h in DIFFICULTY_HINTS[level]):
            return level
    return "进阶"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。！？.!?\n]+", text or "") if len(s.strip()) >= 6]


def rule_summary(item: LearningItem) -> dict:
    sentences = _sentences(item.summary)
    one_liner = sentences[0] if sentences else item.title
    points = sentences[1:4] or [f"主题：{'、'.join(item.tags) or '未分类'}",
                                 f"来源：{item.source}（{item.source_type}）",
                                 "打开原文确认细节后，用自己的话复述一遍。"]
    prereqs = [PREREQUISITES[t] for t in item.tags if t in PREREQUISITES]
    return {"one_liner": one_liner, "key_points": points[:3],
            "why": f"来自 {item.source}，标签 {'、'.join(item.tags) or '未分类'}，"
                   f"热度 {safe_float(item.heat):g}，适合加入今日学习清单。",
            "prerequisites": prereqs or ["无特殊前置"],
            "difficulty": classify_difficulty(item), "engine": "rule"}


def _llm_config() -> tuple[str, str, str] | None:
    key = os.environ.get("LEARNING_ROUTER_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not key:
        return None
    base = os.environ.get("LEARNING_ROUTER_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    # 密钥走 Authorization 头：非本机地址必须 https，避免明文泄露
    parsed = urlparse(base)
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("LEARNING_ROUTER_LLM_BASE_URL 非本机地址必须使用 https")
    model = os.environ.get("LEARNING_ROUTER_LLM_MODEL", "gpt-4o-mini")
    return key, base, model


def _validate_llm_summary(parsed) -> dict:
    """校验并规范化 LLM 返回；字段缺失/类型不对就抛错，由调用方降级规则版。

    否则 key_points 是字符串时简报会把每个字符 join 出来，缺字段会 KeyError。
    """
    if not isinstance(parsed, dict):
        raise ValueError("LLM 摘要不是 JSON 对象")
    def _str_list(value) -> list[str]:
        if isinstance(value, str):
            return [value] if value.strip() else []
        if isinstance(value, list):
            return [str(v) for v in value if str(v).strip()]
        return []
    one_liner = str(parsed.get("one_liner") or "").strip()
    key_points = _str_list(parsed.get("key_points"))[:3]
    if not one_liner or not key_points:
        raise ValueError("LLM 摘要缺少 one_liner/key_points")
    difficulty = str(parsed.get("difficulty") or "进阶")
    if difficulty not in ("入门", "进阶", "高级"):
        difficulty = "进阶"
    return {"one_liner": one_liner, "key_points": key_points,
            "why": str(parsed.get("why") or ""),
            "prerequisites": _str_list(parsed.get("prerequisites")) or ["无特殊前置"],
            "difficulty": difficulty}


def llm_summary(item: LearningItem, timeout: int = 30) -> dict:
    cfg = _llm_config()
    if not cfg:
        raise RuntimeError("未配置 LLM API key")
    key, base, model = cfg
    prompt = ("把下面这条学习信息提炼成 JSON，字段：one_liner(一句话)、key_points(3个要点数组)、"
              "why(为什么值得学)、prerequisites(前置知识数组)、difficulty(入门/进阶/高级)。"
              f"\n标题：{item.title}\n来源：{item.source}\n摘要：{item.summary}\n标签：{item.tags}")
    body = json.dumps({"model": model, "temperature": 0.3,
                       "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    raw = fetch_bytes(f"{base}/chat/completions", data=body, timeout=timeout, headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    data = json.loads(raw.decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    match = re.search(r"\{.*\}", content, re.S)
    if not match:
        raise ValueError("LLM 返回中没有 JSON")
    parsed = _validate_llm_summary(json.loads(match.group(0)))
    parsed["engine"] = f"llm:{model}"
    return parsed


def summarize_item(item: LearningItem, use_llm: bool = True) -> dict:
    """有 LLM key 时用 LLM，任何失败自动降级到规则版。"""
    if use_llm:
        try:
            if _llm_config():
                return llm_summary(item)
        except Exception:
            pass  # 配置错误/网络/返回格式不对，全部降级规则版
    return rule_summary(item)
