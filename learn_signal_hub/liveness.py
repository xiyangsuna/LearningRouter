"""链接存活检查：课程死链标记与证书官方链接复核共用。

纪律：
- 只用 HEAD（不支持时退到 Range GET 读 1 字节），不抓正文；
- 顺序请求 + 小延迟 + 每轮上限，尊重目标站限流；
- 只有 404/410 判死链；401/403/5xx/超时判 unknown（反爬墙不等于失效），
  避免把活着但挡爬虫的官方页误标失效；
- 结果带 checked_at 与最终 URL，报告里如实呈现跳转。
只用标准库。
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .http_client import validate_http_url
from .models import normalize_url

USER_AGENT = "LearningRouter/1.2 (+https://github.com/xiyangsuna/LearningRouter)"
_DEAD_CODES = {404, 410}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _request(url: str, method: str, timeout: int):
    headers = {"User-Agent": USER_AGENT}
    if method == "GET":
        headers["Range"] = "bytes=0-0"
    req = urllib.request.Request(url, method=method, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout)


def check_url(url: str, timeout: int = 8) -> dict:
    """检查单个 URL 存活。返回 {status, http_status, final_url, redirected, checked_at, error}。"""
    result = {"status": "unknown", "http_status": None, "final_url": "",
              "redirected": False, "checked_at": _now(), "error": ""}
    try:
        validate_http_url(url)
    except ValueError as exc:
        result["error"] = str(exc)
        return result
    last_exc: Exception | None = None
    for method in ("HEAD", "GET"):
        try:
            with _request(url, method, timeout) as resp:
                code = int(getattr(resp, "status", 200) or 200)
                final = resp.geturl() or url
                if method == "GET":
                    resp.read(1)
            result["http_status"] = code
            result["final_url"] = final
            result["redirected"] = normalize_url(final) != normalize_url(url)
            result["status"] = "alive" if 200 <= code < 400 else "unknown"
            return result
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            if method == "HEAD" and code in (405, 501):
                last_exc = exc
                continue  # 服务器不支持 HEAD，退到 Range GET
            result["http_status"] = code
            result["final_url"] = exc.geturl() or url
            result["redirected"] = normalize_url(result["final_url"]) != normalize_url(url)
            result["status"] = "dead" if code in _DEAD_CODES else "unknown"
            result["error"] = f"HTTP {code}"
            return result
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_exc = exc
            if method == "HEAD":
                continue
            result["error"] = str(getattr(exc, "reason", exc))[:200]
            return result
    result["error"] = str(last_exc)[:200] if last_exc else "检查失败"
    return result


def check_urls(urls: list[str], cap: int = 60, delay: float = 0.15,
               timeout: int = 8, checker=check_url) -> dict[str, dict]:
    """顺序检查一批 URL（去重、限量、带缓存语义：同 URL 只查一次）。"""
    out: dict[str, dict] = {}
    for url in urls:
        if not url or url in out:
            continue
        if len(out) >= max(0, int(cap)):
            break
        out[url] = checker(url, timeout=timeout)
        if delay:
            time.sleep(delay)
    return out


def annotate_liveness(items, cap: int = 60, delay: float = 0.15,
                      checker=check_url, item_types=("course",)) -> dict:
    """给条目 extra 写入 liveness_* 字段；返回 {checked, alive, dead, unknown} 计数。

    只检查 item_types 内的条目；超限未查的条目保持原状态（不假装查过）。
    """
    targets = [i for i in items if i.item_type in item_types and i.url]
    results = check_urls([i.url for i in targets], cap=cap, delay=delay, checker=checker)
    counts = {"checked": 0, "alive": 0, "dead": 0, "unknown": 0}
    for item in targets:
        res = results.get(item.url)
        if res is None:
            continue
        item.extra["liveness_status"] = res["status"]
        item.extra["liveness_checked_at"] = res["checked_at"]
        item.extra["liveness_http_status"] = res["http_status"]
        item.extra["liveness_final_url"] = res["final_url"]
        item.extra["liveness_redirected"] = res["redirected"]
        counts["checked"] += 1
        counts[res["status"]] += 1
    return counts


def is_dead(item) -> bool:
    return (getattr(item, "extra", {}) or {}).get("liveness_status") == "dead"


def render_cert_liveness_report(certs: list[dict], results: dict[str, dict],
                                generated_at: str | None = None) -> str:
    """证书官方链接复核报告（Markdown）：一键生成，人话结论 + 明细表。"""
    generated_at = generated_at or _now()
    rows = []
    counts = {"alive": 0, "dead": 0, "unknown": 0, "unchecked": 0}
    for cert in certs:
        res = results.get(cert.get("official_url", ""))
        if res is None:
            counts["unchecked"] += 1
            rows.append((cert, None))
            continue
        counts[res["status"]] += 1
        rows.append((cert, res))
    lines = ["# 证书官方链接存活复核报告", "",
             f"生成时间：{generated_at}（UTC）",
             f"共 {len(certs)} 张证书：存活 {counts['alive']}，失效 {counts['dead']}，"
             f"未知（反爬/超时/5xx）{counts['unknown']}，未检查 {counts['unchecked']}。",
             "",
             "判定口径：HEAD/Range 请求 2xx-3xx 为存活，404/410 为失效；"
             "401/403/5xx/超时记未知（官方站挡爬虫不等于链接失效），需人工点开复核。",
             ""]
    dead = [(c, r) for c, r in rows if r and r["status"] == "dead"]
    if dead:
        lines += ["## 需要处理：失效链接", ""]
        for cert, res in dead:
            lines.append(f"- **{cert['name']}（{cert['code']}）**：{cert['official_url']} "
                         f"返回 HTTP {res['http_status']}，请到颁发机构官网找新链接后更新目录。")
        lines.append("")
    redirected = [(c, r) for c, r in rows if r and r.get("redirected") and r["status"] == "alive"]
    if redirected:
        lines += ["## 已跳转（链接存活但地址变了）", ""]
        for cert, res in redirected:
            lines.append(f"- {cert['name']}（{cert['code']}）：{cert['official_url']} → {res['final_url']}")
        lines.append("")
    lines += ["## 明细", "",
              "| 证书 | 代码 | 状态 | HTTP | 检查时间 | 官方链接 |",
              "|---|---|---|---|---|---|"]
    label = {"alive": "存活", "dead": "失效", "unknown": "未知"}
    for cert, res in rows:
        if res is None:
            lines.append(f"| {cert['name']} | {cert['code']} | 未检查 | - | - | {cert['official_url']} |")
        else:
            lines.append(f"| {cert['name']} | {cert['code']} | {label.get(res['status'], res['status'])} "
                         f"| {res['http_status'] or '-'} | {res['checked_at']} | {cert['official_url']} |")
    lines += ["", "复核命令：`python3 -m learn_signal_hub.cli cert-check`（顺序请求，带延迟，不并发轰炸官方站）。", ""]
    return "\n".join(lines)
