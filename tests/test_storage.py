"""SQLite 存储测试：入库去重、查询搜索、收藏/已读/笔记/反馈、个人化权重。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from learn_signal_hub.models import LearningItem
from learn_signal_hub.storage import LearningStore


def _store_with_items():
    store = LearningStore(":memory:")
    items = [
        LearningItem(title="Agent 记忆入门", url="https://example.com/agent?utm_source=x",
                     source="rss", summary="智能体长期记忆", tags=["AI", "Agent"], heat=100),
        LearningItem(title="RAG 知识库实战", url="https://example.com/rag",
                     source="github", source_type="project", summary="向量检索",
                     tags=["RAG", "Python"], heat=500, extra={"language": "Python"}),
        LearningItem(title="React 前端路线", url="https://example.com/react",
                     source="rss", summary="前端学习", tags=["Frontend"], heat=50),
    ]
    return store, items


def test_upsert_dedup():
    store, items = _store_with_items()
    result = store.upsert_items(items)
    assert result == {"inserted": 3, "updated": 0, "total": 3}
    again = store.upsert_items(items)  # 重复采集只更新，不新增
    assert again["inserted"] == 0 and store.count() == 3
    store.close()


def test_search_and_tag_filter():
    store, items = _store_with_items()
    store.upsert_items(items)
    assert len(store.list_items(search="Agent")) == 1
    assert len(store.list_items(tag="Python")) == 1
    assert len(store.list_items(source="rss")) == 2
    assert store.list_items()[0]["title"] == "RAG 知识库实战"  # 热度优先
    store.close()


def test_favorite_read_note_feedback():
    store, items = _store_with_items()
    store.upsert_items(items)
    item_id = items[0].id
    assert store.set_favorite(item_id, True)
    assert store.set_read(item_id, True)
    assert store.set_feedback(item_id, 1)
    note = store.add_note(item_id, "周末做一个小实验")
    assert note and note["body"] == "周末做一个小实验"
    data = store.get(item_id)
    assert data["favorite"] and data["read"] and data["feedback"] == 1
    assert len(data["notes"]) == 1
    assert len(store.list_items(favorite=True)) == 1
    assert store.get("不存在的id") is None
    assert store.add_note("不存在的id", "x") is None
    store.close()


def test_personal_weights_and_stats():
    store, items = _store_with_items()
    store.upsert_items(items)
    store.set_favorite(items[0].id, True)
    store.set_feedback(items[1].id, -1)
    weights = store.personal_tag_weights()
    assert weights["Agent"] > 0 and weights["RAG"] < 0
    stats = store.stats()
    assert stats["total"] == 3 and stats["favorites"] == 1
    assert stats["by_source"]["rss"] == 2 and stats["tags"]["AI"] == 1
    store.close()


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in tests:
        fn(); print(f"PASS {fn.__name__}")
    print(f"全部 {len(tests)} 个测试通过")
