"""审计修复回归测试：安全、健壮性、去重/打标正确性。

覆盖：负热度评分、标签词边界、URL 规范化去凭据、空标题去重、
XML 实体拒绝、LIKE 转义、配置语义、收藏校验、请求大小/重试、
单 feed 失败隔离、LLM 返回校验、公网数据链接清洗、Web 接口校验。
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub import http_client
from learn_signal_hub.collectors import collect_all, reddit, rss_aggregator
from learn_signal_hub.collectors.favorites import add_favorite, import_favorites, list_favorites
from learn_signal_hub.collectors.rss_aggregator import dedup_items, parse_feed, tag_text
from learn_signal_hub.config import interest_weights, load_config
from learn_signal_hub.models import LearningItem, is_safe_http_url, normalize_url
from learn_signal_hub.pipeline.scoring import score_item
from learn_signal_hub.pipeline.summarize import _validate_llm_summary, summarize_item
from learn_signal_hub.site import build_site_data, write_site
from learn_signal_hub.storage import LearningStore
from learn_signal_hub.web.server import create_server


def test_negative_and_weird_heat_scoring():
    # Reddit 差评热度为负，旧版 math.log10(负数) 直接崩
    assert score_item(LearningItem(title="x", url="https://e.com/1", heat=-5)) >= 0
    assert score_item(LearningItem(title="x", url="https://e.com/2", heat=float("nan"))) >= 0
    assert score_item(LearningItem(title="x", url="https://e.com/3", heat=10**9)) < 2


def test_tagging_word_boundaries():
    assert tag_text("He said the available email is in storage, start again") == []
    tags = tag_text("AI agents and RAG papers, GPT-4 stars")
    assert {"AI", "Agent", "RAG", "Paper", "Project"} <= set(tags)


def test_normalize_url_strips_credentials_and_sorts_query():
    a = normalize_url("https://user:pass@Example.com:443/a/?b=2&utm_source=x&a=1#top")
    b = normalize_url("https://example.com/a?a=1&b=2")
    assert a == b == "https://example.com/a?a=1&b=2"
    assert not is_safe_http_url("javascript:alert(1)")
    assert not is_safe_http_url("data:text/html,hi")
    assert is_safe_http_url("https://example.com/x")


def test_dedup_empty_titles_and_favorite_merge():
    items = [LearningItem(title="", url="https://e.com/1"),
             LearningItem(title="", url="https://e.com/2")]
    assert len(dedup_items(items)) == 2  # 空标题不误杀
    dup = [LearningItem(title="同一篇文章标题", url="https://e.com/a", heat=1000),
           LearningItem(title="同一篇文章标题", url="https://e.com/a?utm_source=x",
                        source="favorites", heat=100, tags=["AI"],
                        extra={"favorite": True})]
    kept = dedup_items(dup)
    assert len(kept) == 1 and kept[0].extra.get("favorite") is True
    assert "AI" in kept[0].tags


def test_parse_feed_rejects_entities_and_strips_html():
    try:
        parse_feed('<!DOCTYPE rss [<!ENTITY x "y">]><rss><channel/></rss>')
        raise AssertionError("应拒绝 ENTITY")
    except ValueError:
        pass
    xml = ("<rss><channel><item><title>T</title><link>https://e.com</link>"
           "<description>&lt;p&gt;hi &amp; bye&lt;/p&gt;</description>"
           "</item></channel></rss>")
    assert parse_feed(xml)[0].summary == "hi & bye"
    atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title>'
            '<link rel="self" href="https://e.com/feed"/>'
            '<link rel="alternate" href="https://e.com/post"/></entry></feed>')
    assert parse_feed(atom)[0].url == "https://e.com/post"


def test_storage_empty_url_like_escape_and_limit():
    store = LearningStore(":memory:")
    store.upsert_item(LearningItem(title="A", url="", source="rss"))
    store.upsert_item(LearningItem(title="B", url="", source="rss"))
    assert store.count() == 2  # 空 URL 不互相覆盖
    store.upsert_item(LearningItem(title="100% 覆盖", url="https://e.com/p", tags=["AI"]))
    assert len(store.list_items(search="%")) == 1  # % 按字面匹配
    assert store.list_items(tag="%") == []
    assert store.list_items(limit=0) == []
    assert store.add_note(store.list_items()[0]["id"], "   ") is None
    store.close()


def test_config_interests_replace_and_weights_clamped():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.json"
        cfg.write_text(json.dumps({"interests": {"Python": 0.5}}), encoding="utf-8")
        config = load_config(cfg)
        assert config["interests"] == {"Python": 0.5}  # 删掉的标签不再偏好
    assert interest_weights({"interests": {"AI": 5, "Bad": "x"}}) == {"AI": 1.0}


def test_favorites_validation_and_normalized_dedup():
    with tempfile.TemporaryDirectory() as tmp:
        fav = Path(tmp) / "favorites.json"
        try:
            add_favorite("javascript:alert(1)", path=fav)
            raise AssertionError("应拒绝 javascript: 链接")
        except ValueError:
            pass
        add_favorite("https://e.com/a?utm_source=x", "A", path=fav)
        add_favorite("https://e.com/a", "A2", path=fav)
        assert len(list_favorites(fav)) == 1
        imp = Path(tmp) / "import.json"
        imp.write_text(json.dumps([{"url": "https://e.com/b"},
                                   {"url": "javascript:alert(1)"}]), encoding="utf-8")
        assert import_favorites(imp, path=fav) == 1  # 不安全链接跳过
        assert len(list_favorites(fav)) == 2


class _FakeResp:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self._body[:n] if n and n > 0 else self._body


def test_http_client_scheme_size_and_retry():
    try:
        http_client.fetch_bytes("file:///etc/passwd")
        raise AssertionError("应拒绝 file://")
    except ValueError:
        pass
    with mock.patch.object(http_client.urllib.request, "urlopen",
                           return_value=_FakeResp(b"x" * 100)):
        try:
            http_client.fetch_bytes("https://e.com", max_bytes=10)
            raise AssertionError("应拒绝超大响应")
        except ValueError:
            pass
    calls = {"n": 0}

    def flaky(req, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.URLError("抖动")
        return _FakeResp(b"ok")

    with mock.patch.object(http_client.urllib.request, "urlopen", side_effect=flaky), \
            mock.patch.object(http_client.time, "sleep", lambda *_: None):
        assert http_client.fetch_bytes("https://e.com") == b"ok"
    assert calls["n"] == 2


def test_collect_rss_partial_failure_and_unknown_source():
    good = [LearningItem(title="好文章标题", url="https://e.com/good", source="rss")]

    def fake_fetch(feed, timeout=15, **kwargs):  # fetch_feed 现含 platform/kind/source 参数
        if "bad" in feed:
            raise RuntimeError("feed 挂了")
        return good

    config = {"sources": {"rss": {"enabled": True,
                                  "feeds": ["https://bad.example/feed",
                                            "https://e.com/feed"]}}}
    with mock.patch.object(rss_aggregator, "fetch_feed", side_effect=fake_fetch):
        items, errors = collect_all(config, sources=["rss"])
    assert len(items) == 1 and not errors  # 单 feed 失败不丢其他结果、不降级样例
    items, errors = collect_all({}, sources=["不存在的源"], sample=True)
    assert items == [] and "不存在的源" in errors


def test_reddit_subreddit_validation():
    for bad in ("../etc", "a/b", "x?limit=1", ""):
        try:
            reddit.fetch_reddit([bad])
            raise AssertionError(f"应拒绝 {bad!r}")
        except Exception:
            pass


def test_llm_summary_validation_and_https_fallback():
    parsed = _validate_llm_summary({"one_liner": "一句话", "key_points": "单个要点",
                                    "difficulty": "未知"})
    assert parsed["key_points"] == ["单个要点"] and parsed["difficulty"] == "进阶"
    try:
        _validate_llm_summary({"key_points": []})
        raise AssertionError("缺字段应抛错")
    except ValueError:
        pass
    old = {k: os.environ.get(k) for k in
           ("LEARNING_ROUTER_LLM_API_KEY", "LEARNING_ROUTER_LLM_BASE_URL")}
    os.environ["LEARNING_ROUTER_LLM_API_KEY"] = "test-key"
    os.environ["LEARNING_ROUTER_LLM_BASE_URL"] = "http://example.com/v1"  # 明文传密钥
    try:
        result = summarize_item(LearningItem(title="T", url="https://e.com",
                                            summary="第一句内容。第二句内容。"))
        assert result["engine"] == "rule"  # 配置不安全时降级，不发请求
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_site_unsafe_url_dedup_and_atomic_write():
    items = [LearningItem(title="危险链接文章", url="javascript:alert(1)", source="rss"),
             LearningItem(title="危险链接文章", url="javascript:alert(1)", source="rss"),
             LearningItem(title="正常文章标题", url="https://e.com/a", source="rss")]
    data = build_site_data(items)
    assert data["stats"]["total"] == 2  # 重复条目去重
    assert all(not i["url"].startswith("javascript:") for i in data["items"])
    with tempfile.TemporaryDirectory() as tmp:
        files = write_site(data, Path(tmp) / "docs")
        assert Path(files["data"]).exists() and Path(files["index"]).exists()
        assert not list(Path(tmp).rglob("*.tmp"))  # 原子写不留临时文件


def _raw(base, path, body=None, headers=None):
    data = body.encode() if isinstance(body, str) else body
    req = urllib.request.Request(base + path, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


def test_web_security_and_input_validation():
    with tempfile.TemporaryDirectory() as tmp:
        server = create_server("127.0.0.1", 0, Path(tmp) / "web.db", seed_sample=True)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        json_headers = {"Content-Type": "application/json"}
        try:
            status, headers, _ = _raw(base, "/")
            assert status == 200
            assert headers.get("X-Content-Type-Options") == "nosniff"
            assert headers.get("X-Frame-Options") == "DENY"
            assert "Content-Security-Policy" in headers
            assert _raw(base, "/api/items?limit=abc")[0] == 400
            assert _raw(base, "/api/items?limit=-5")[0] == 200  # 钳制不崩
            # 跨站简单请求（text/plain）不能驱动本机 POST
            assert _raw(base, "/api/add", '{"url":"https://e.com/x"}',
                        {"Content-Type": "text/plain"})[0] == 400
            assert _raw(base, "/api/add", '{"url":"javascript:alert(1)"}',
                        json_headers)[0] == 400
            assert _raw(base, "/api/add", '["不是对象"]', json_headers)[0] == 400
            _, _, body = _raw(base, "/api/items?limit=1")
            item_id = json.loads(body)["items"][0]["id"]
            assert _raw(base, f"/api/items/{item_id}/feedback",
                        '{"value": 99}', json_headers)[0] == 400
            assert _raw(base, f"/api/items/{item_id}/favorite",
                        '{"favorite": "false"}', json_headers)[0] == 400
            assert _raw(base, f"/api/items/{item_id}/notes",
                        '{"body": "  "}', json_headers)[0] == 400
            assert _raw(base, f"/api/items/{item_id}/extra")[0] == 404
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
