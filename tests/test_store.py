from datetime import date

import pytest

from homekeeper.core import NewItem
from homekeeper.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


NEW = NewItem(name="RO filter", interval_days=180, last_replaced=date(2026, 6, 1))


def test_add_and_list(store):
    item = store.add_item(100, NEW)
    assert item.id is not None
    assert store.list_items(100) == [item]
    assert item.name == "RO filter"
    assert item.last_notified is None


def test_list_is_scoped_by_chat(store):
    store.add_item(100, NEW)
    assert store.list_items(200) == []


def test_all_items_spans_chats(store):
    store.add_item(100, NEW)
    store.add_item(200, NEW)
    assert len(store.all_items()) == 2


def test_mark_replaced_resets_cycle(store):
    item = store.add_item(100, NEW)
    store.mark_notified(item.id, date(2026, 12, 10))
    assert store.mark_replaced(item.id, 100, date(2026, 12, 11)) is not None
    updated = store.list_items(100)[0]
    assert updated.last_replaced == date(2026, 12, 11)
    assert updated.last_notified is None


def test_mark_replaced_other_chat_returns_none(store):
    item = store.add_item(100, NEW)
    assert store.mark_replaced(item.id, 200, date(2026, 12, 11)) is None
    assert store.list_items(100)[0].last_replaced == date(2026, 6, 1)


def test_mark_notified(store):
    item = store.add_item(100, NEW)
    store.mark_notified(item.id, date(2026, 12, 11))
    assert store.list_items(100)[0].last_notified == date(2026, 12, 11)


def test_delete_item(store):
    item = store.add_item(100, NEW)
    assert store.delete_item(item.id, 200) is False
    assert store.delete_item(item.id, 100) is True
    assert store.list_items(100) == []


def test_data_persists_across_instances(tmp_path):
    path = tmp_path / "p.db"
    s1 = Store(path)
    s1.add_item(100, NEW)
    s1.close()
    s2 = Store(path)
    assert len(s2.list_items(100)) == 1
    s2.close()
