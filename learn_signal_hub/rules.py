"""规则过滤引擎（v1.6，ROADMAP P2#3）。

规则：按关键词（标题/摘要）/来源/频道/技能/平台匹配 →
动作 hide（隐藏）/ pin（置顶）/ tag（打标）/ mute-source（整源静音）。
存 rules.json（可导入导出），CLI `rules list|add|remove|test`、
仪表盘 API、公网页 localStorage 三端同语义（JS parity 测试守卫）。

优先级（确定性，先后无关）：
  mute-source > hide > pin > tag
即任一 mute/hide 命中 → 隐藏（即使同时命中 pin）；
pin 只影响可见条目的排序（置顶组内保持原序）；
tag 给可见条目补标签并重导技能。
隐藏条目在信息流/简报/推荐/路线全表面排除，界面显示
「已按规则隐藏 N 条」并提供显示隐藏开关。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RULES_FILE = ROOT / "rules.json"
ACTIONS = ("hide", "pin", "tag", "mute-source")
MATCH_KEYS = ("keyword", "source", "channel", "skill", "platform")


def _field(item, name, default=""):
    if isinstance(item, dict):
        if name == "extra":
            return item.get("extra") or item.get("meta") or {}
        return item.get(name, default)
    return getattr(item, name, default)


def _item_id(item) -> str:
    if isinstance(item, dict):
        return str(item.get("id") or "")
    return str(getattr(item, "id", "") or "")


def normalize_rule(rule: dict, index: int = 0) -> dict:
    """校验并规范化一条规则；非法规则抛 ValueError（人话）。"""
    if not isinstance(rule, dict):
        raise ValueError("规则必须是 JSON 对象")
    action = str(rule.get("action") or "").strip().lower()
    if action not in ACTIONS:
        raise ValueError(f"规则动作必须是 {'/'.join(ACTIONS)}，收到 {action!r}")
    match_raw = rule.get("match") or {}
    if not isinstance(match_raw, dict):
        raise ValueError("规则 match 必须是对象")
    match = {k: str(match_raw.get(k) or "").strip() for k in MATCH_KEYS}
    if action == "mute-source" and not match["source"]:
        raise ValueError("mute-source 规则需要 match.source")
    if action != "mute-source" and not any(match.values()):
        raise ValueError("规则至少需要一个匹配条件（keyword/source/channel/skill/platform）")
    tag = str(rule.get("tag") or "").strip()
    if action == "tag" and not tag:
        raise ValueError("tag 动作需要 tag 字段")
    return {
        "id": str(rule.get("id") or f"rule-{index + 1}").strip()[:60],
        "name": str(rule.get("name") or "").strip()[:80],
        "enabled": bool(rule.get("enabled", True)),
        "match": match,
        "action": action,
        "tag": tag[:40],
    }


def normalize_rules(rules) -> list[dict]:
    out = []
    seen: set[str] = set()
    for i, raw in enumerate(rules or []):
        rule = normalize_rule(raw, i)
        base, suffix = rule["id"], 2
        while rule["id"] in seen:
            rule["id"] = f"{base}-{suffix}"
            suffix += 1
        seen.add(rule["id"])
        out.append(rule)
    return out


def load_rules(path: str | Path | None = None, config: dict | None = None) -> list[dict]:
    """加载规则：显式 path > config.rules_file > config.rules（内联）> ./rules.json。"""
    if path is None and config:
        path = (config or {}).get("rules_file")
    if path is None and config and isinstance((config or {}).get("rules"), list):
        return normalize_rules(config["rules"])
    target = Path(path) if path else DEFAULT_RULES_FILE
    if not target.is_absolute():
        target = ROOT / target
    if not target.exists():
        return []
    data = json.loads(target.read_text(encoding="utf-8"))
    rules = data.get("rules") if isinstance(data, dict) else data
    return normalize_rules(rules or [])


def save_rules(rules, path: str | Path | None = None) -> Path:
    target = Path(path) if path else DEFAULT_RULES_FILE
    if not target.is_absolute():
        target = ROOT / target
    payload = {"version": 1, "rules": normalize_rules(rules)}
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    return target


def rules_file_for(config: dict | None = None) -> Path:
    path = (config or {}).get("rules_file") or "rules.json"
    target = Path(path)
    return target if target.is_absolute() else ROOT / target


def _keyword_hit(keyword: str, text: str) -> bool:
    keyword = keyword.strip().lower()
    if not keyword:
        return False
    if any(ord(ch) > 127 for ch in keyword):
        return keyword in text
    return re.search(r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])",
                     text) is not None


def rule_matches(rule: dict, item) -> bool:
    """单条规则是否命中条目（match 内多条件为 AND）。"""
    if not rule.get("enabled", True):
        return False
    match = rule.get("match") or {}
    if rule.get("action") == "mute-source":
        return str(_field(item, "source") or "") == match.get("source", "")
    keyword = match.get("keyword", "")
    if keyword:
        text = f"{_field(item, 'title')} {_field(item, 'summary')}".lower()
        if not _keyword_hit(keyword, text):
            return False
    if match.get("source") and str(_field(item, "source") or "") != match["source"]:
        return False
    if match.get("channel") and str(_field(item, "item_type") or "") != match["channel"]:
        return False
    if match.get("platform") and str(_field(item, "platform") or "") != match["platform"]:
        return False
    if match.get("skill"):
        skills = list(_field(item, "skills", []) or []) + list(_field(item, "job_skills", []) or [])
        tags = list(_field(item, "tags", []) or [])
        if match["skill"] not in skills and match["skill"] not in tags:
            return False
    return True


def apply_rules(items, rules) -> dict:
    """应用规则集，返回 {visible, hidden, hidden_ids, pinned_ids, muted_sources,
    tagged: {item_id: [tags]}, hidden_count}。

    visible 保序（pin 组在前）；tag 动作直接写回 LearningItem 的 tags/skills
    （dict 条目写回 tags/skills 键），便于后续表面共用。
    """
    rules = normalize_rules(rules or [])
    active = [r for r in rules if r["enabled"]]
    muted = {r["match"]["source"] for r in active if r["action"] == "mute-source"}
    visible, hidden, pinned_ids, tagged = [], [], [], {}
    pinned_set: set[str] = set()
    for item in items or []:
        item_id = _item_id(item)
        source = str(_field(item, "source") or "")
        hide = source in muted
        pin = False
        tags_to_add: list[str] = []
        for rule in active:
            if rule["action"] == "mute-source":
                continue
            if not rule_matches(rule, item):
                continue
            if rule["action"] == "hide":
                hide = True
            elif rule["action"] == "pin":
                pin = True
            elif rule["action"] == "tag":
                tags_to_add.append(rule["tag"])
        if hide:
            hidden.append(item)
            continue
        if tags_to_add:
            tagged[item_id] = tags_to_add
            _apply_tags(item, tags_to_add)
        if pin:
            pinned_ids.append(item_id)
            pinned_set.add(item_id)
        visible.append(item)
    ordered = [i for i in visible if _item_id(i) in pinned_set] + \
              [i for i in visible if _item_id(i) not in pinned_set]
    return {"visible": ordered, "hidden": hidden,
            "hidden_ids": [_item_id(i) for i in hidden],
            "hidden_count": len(hidden), "pinned_ids": pinned_ids,
            "muted_sources": sorted(muted), "tagged": tagged}


def _apply_tags(item, tags: list[str]) -> None:
    from .skills import derive_skills
    if isinstance(item, dict):
        merged = sorted(set(item.get("tags") or []) | set(tags))
        item["tags"] = merged
        # 打标只增不减：保留已有技能，新增标签推导出的技能并入
        item["skills"] = sorted(set(item.get("skills") or []) |
                                set(derive_skills(merged, item.get("job_skills") or [])))
        return
    item.tags = sorted(set(item.tags or []) | set(tags))
    item.skills = sorted(set(item.skills or []) |
                         set(derive_skills(item.tags, item.job_skills or [])))


def visible_items(items, rules) -> tuple[list, dict]:
    """便捷入口：返回 (可见条目, 规则结果摘要)。"""
    result = apply_rules(items, rules)
    return result["visible"], result


def test_rules(items, rules) -> dict:
    """规则试运行：每条规则命中数 + 总隐藏/置顶数（CLI rules test 用）。"""
    rules = normalize_rules(rules or [])
    per_rule = []
    for rule in rules:
        hits = sum(1 for i in items or [] if rule_matches(rule, i)) if rule["enabled"] else 0
        per_rule.append({"id": rule["id"], "name": rule["name"],
                         "action": rule["action"], "enabled": rule["enabled"],
                         "hits": hits})
    result = apply_rules(items, rules)
    return {"rules": per_rule, "hidden_count": result["hidden_count"],
            "pinned_count": len(result["pinned_ids"]),
            "muted_sources": result["muted_sources"],
            "tagged_count": len(result["tagged"])}


def describe_rule(rule: dict) -> str:
    match = rule.get("match") or {}
    conds = []
    if match.get("keyword"):
        conds.append(f"关键词「{match['keyword']}」")
    if match.get("source"):
        conds.append(f"来源 {match['source']}")
    if match.get("channel"):
        conds.append(f"频道 {match['channel']}")
    if match.get("skill"):
        conds.append(f"技能 {match['skill']}")
    if match.get("platform"):
        conds.append(f"平台 {match['platform']}")
    action = {"hide": "隐藏", "pin": "置顶", "tag": f"打标 {rule.get('tag', '')}",
              "mute-source": "整源静音"}.get(rule.get("action"), rule.get("action"))
    return f"{' + '.join(conds) or '无条件'} → {action}"
