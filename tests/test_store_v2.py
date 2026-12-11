"""Store: vehicles, records, readings, and migration of the v1 database."""

import sqlite3
from datetime import date

import pytest

from homekeeper.core import NewItem, Reading
from homekeeper.store import Store

CAR = NewItem(name="機油", interval_days=365, last_replaced=date(2026, 6, 1),
              interval_km=10000, last_km=40000, vehicle="車子", note="0W-16")
FILTER = NewItem(name="RO", interval_days=180, last_replaced=date(2026, 6, 1))


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_add_car_item_creates_vehicle_record_and_reading(store):
    item = store.add_item(100, CAR)
    assert (item.interval_km, item.last_km, item.note) == (10000, 40000, "0W-16")
    [v] = store.list_vehicles(100)
    assert (v.name, item.vehicle_id) == ("車子", v.id)
    assert store.readings(v.id) == [Reading(date(2026, 6, 1), 40000)]
    [(rec, name)] = store.list_records(100)
    assert (name, rec.date, rec.km) == ("機油", date(2026, 6, 1), 40000)


def test_same_vehicle_name_is_reused(store):
    store.add_item(100, CAR)
    store.add_item(100, NewItem(name="冷氣濾網", interval_days=365,
                                last_replaced=date(2026, 7, 1), vehicle="車子"))
    assert len(store.list_vehicles(100)) == 1


def test_filter_item_has_no_vehicle_or_reading(store):
    item = store.add_item(100, FILTER)
    assert item.vehicle_id is None
    assert store.list_vehicles(100) == []


def test_mark_replaced_creates_record_and_resets(store):
    item = store.add_item(100, CAR)
    store.mark_notified(item.id, date(2026, 12, 10))
    rec = store.mark_replaced(item.id, 100, date(2026, 12, 11))
    assert rec.date == date(2026, 12, 11) and rec.km is None
    [updated] = store.list_items(100)
    assert (updated.last_replaced, updated.last_km, updated.last_notified) == (date(2026, 12, 11), None, None)
    assert len(store.list_records(100)) == 2


def test_mark_replaced_other_chat_returns_none(store):
    item = store.add_item(100, CAR)
    assert store.mark_replaced(item.id, 200, date(2026, 12, 11)) is None


def test_update_record_sets_km_on_item_and_adds_reading(store):
    item = store.add_item(100, CAR)
    rec = store.mark_replaced(item.id, 100, date(2026, 12, 11))
    updated = store.update_record(rec.id, 100, km=50000, cost=1800, note="原廠")
    assert (updated.km, updated.cost, updated.note) == (50000, 1800, "原廠")
    assert store.list_items(100)[0].last_km == 50000
    assert store.readings(item.vehicle_id)[-1] == Reading(date(2026, 12, 11), 50000)


def test_update_record_other_chat_returns_none(store):
    item = store.add_item(100, CAR)
    rec = store.mark_replaced(item.id, 100, date(2026, 12, 11))
    assert store.update_record(rec.id, 200, km=1, cost=None, note=None) is None


def test_list_records_newest_first_and_filtered(store):
    a = store.add_item(100, CAR)
    store.add_item(100, FILTER)
    store.mark_replaced(a.id, 100, date(2026, 12, 11))
    rows = store.list_records(100)
    assert [r.date for r, _ in rows] == [date(2026, 12, 11), date(2026, 6, 1), date(2026, 6, 1)]
    assert {n for _, n in store.list_records(100, item_id=a.id)} == {"機油"}
    assert store.list_records(200) == []


def test_readings_add_and_undo(store):
    store.add_item(100, CAR)
    [v] = store.list_vehicles(100)
    store.add_reading(v.id, date(2026, 12, 11), 45000)
    assert store.delete_last_reading(v.id) == Reading(date(2026, 12, 11), 45000)
    assert store.readings(v.id) == [Reading(date(2026, 6, 1), 40000)]


def test_mark_nudged(store):
    store.add_item(100, CAR)
    [v] = store.list_vehicles(100)
    store.mark_nudged(v.id, date(2026, 12, 11))
    assert store.list_vehicles(100)[0].last_nudged == date(2026, 12, 11)


def test_delete_item_removes_its_records(store):
    item = store.add_item(100, CAR)
    assert store.count_records(item.id) == 1
    assert store.delete_item(item.id, 100) is True
    assert store.list_records(100) == []


def test_has_record_on(store):
    item = store.add_item(100, FILTER)
    assert store.has_record_on(item.id, date(2026, 6, 1))
    assert not store.has_record_on(item.id, date(2026, 6, 2))


V1_SCHEMA = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    interval_days INTEGER NOT NULL,
    last_replaced TEXT NOT NULL,
    last_notified TEXT
);
CREATE INDEX idx_items_chat ON items(chat_id);
"""


def make_v1(path):
    conn = sqlite3.connect(path)
    conn.executescript(V1_SCHEMA)
    conn.execute("INSERT INTO items (chat_id, name, interval_days, last_replaced, last_notified) "
                 "VALUES (100, '濾芯', 180, '2026-05-28', '2026-12-11')")
    conn.commit()
    conn.close()


def test_migrates_v1_database(tmp_path):
    path = tmp_path / "v1.db"
    make_v1(path)
    s = Store(path)
    [item] = s.list_items(100)
    assert (item.id, item.name, item.interval_days, item.last_replaced, item.last_notified) == (
        1, "濾芯", 180, date(2026, 5, 28), date(2026, 12, 11))
    assert item.interval_km is None and item.vehicle_id is None
    # The existing last-replaced date becomes the first history record.
    [(rec, name)] = s.list_records(100)
    assert (name, rec.date) == ("濾芯", date(2026, 5, 28))
    s.close()


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / "v1.db"
    make_v1(path)
    Store(path).close()
    s = Store(path)
    assert len(s.list_items(100)) == 1
    assert len(s.list_records(100)) == 1
    s.close()
