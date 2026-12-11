import asyncio
import json
from datetime import date, timedelta

import pytest

from homekeeper.core import NewItem, Reading
from homekeeper.messages import parse_record_marker
from homekeeper.service import (
    add_from_payload,
    add_record_details,
    history_text,
    list_entries,
    record_done,
    report_km,
    send_due_reminders,
)
from homekeeper.store import Store

TODAY = date(2026, 12, 11)
OVERDUE = NewItem(name="RO", interval_days=10, last_replaced=date(2026, 11, 1))
FUTURE = NewItem(name="AC", interval_days=90, last_replaced=date(2026, 12, 1))
CAR = NewItem(name="機油", interval_days=365, last_replaced=date(2026, 12, 1),
              interval_km=10000, last_km=40000, vehicle="車子")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


class FakeSender:
    def __init__(self, fail_for_items=()):
        self.sent = []
        self.fail_for_items = set(fail_for_items)

    async def __call__(self, chat_id, text, item_id):
        if item_id in self.fail_for_items:
            raise RuntimeError("network down")
        self.sent.append((chat_id, item_id, text))


def run(store, allowed, sender, today=TODAY):
    return asyncio.run(send_due_reminders(store, allowed, today, sender))


class TestReminders:
    def test_sends_due_and_marks_notified(self, store):
        due = store.add_item(1, OVERDUE)
        store.add_item(1, FUTURE)
        sender = FakeSender()
        run(store, {1}, sender)
        assert [s[1] for s in sender.sent] == [due.id]
        assert store.list_items(1)[0].last_notified == TODAY

    def test_second_run_same_day_sends_nothing(self, store):
        store.add_item(1, OVERDUE)
        run(store, {1}, FakeSender())
        sender = FakeSender()
        run(store, {1}, sender)
        assert sender.sent == []

    def test_failed_send_is_not_marked_and_others_continue(self, store):
        a = store.add_item(1, OVERDUE)
        b = store.add_item(1, OVERDUE)
        sender = FakeSender(fail_for_items={a.id})
        run(store, {1}, sender)
        assert [s[1] for s in sender.sent] == [b.id]
        by_id = {i.id: i for i in store.list_items(1)}
        assert by_id[a.id].last_notified is None
        assert by_id[b.id].last_notified == TODAY

    def test_non_allowlisted_chat_is_skipped(self, store):
        store.add_item(2, OVERDUE)
        store.add_item(2, CAR)
        sender = FakeSender()
        run(store, {1}, sender)
        assert sender.sent == []

    def test_km_reached_triggers_reminder(self, store):
        item = store.add_item(1, CAR)
        store.add_reading(item.vehicle_id, TODAY - timedelta(days=1), 50100)
        sender = FakeSender()
        run(store, {1}, sender)
        assert [s[1] for s in sender.sent] == [item.id]

    def test_stale_odometer_nudges_once(self, store):
        store.add_item(1, CAR)  # reading on 2026-12-01
        later = TODAY + timedelta(days=30)
        sender = FakeSender()
        run(store, {1}, sender, today=later)
        nudges = [s for s in sender.sent if s[1] is None]
        assert len(nudges) == 1 and "/km" in nudges[0][2]
        sender2 = FakeSender()
        run(store, {1}, sender2, today=later)
        assert [s for s in sender2.sent if s[1] is None] == []


class TestAddFromPayload:
    def test_valid(self, store):
        reply = add_from_payload(store, 1, '{"name":"RO","interval_days":90,"last_replaced":"2026-12-01"}', TODAY)
        assert "已新增" in reply
        assert len(store.list_items(1)) == 1

    def test_invalid_stores_nothing(self, store):
        reply = add_from_payload(store, 1, '{"name":"","interval_days":90}', TODAY)
        assert reply.startswith("新增失敗")
        assert store.list_items(1) == []

    def test_km_lower_than_existing_reading_is_rejected(self, store):
        item = store.add_item(1, CAR)
        store.add_reading(item.vehicle_id, TODAY, 45000)
        raw = json.dumps({"name": "冷氣濾網", "interval_days": 365, "vehicle": "車子",
                          "last_km": 46000, "last_replaced": "2026-12-05"})
        reply = add_from_payload(store, 1, raw, TODAY)
        assert reply.startswith("新增失敗")
        assert len(store.list_items(1)) == 1


class TestRecordDone:
    def test_creates_record_and_prompts_for_km(self, store):
        item = store.add_item(1, CAR)
        text, ask = record_done(store, 1, item.id, TODAY)
        assert ask and parse_record_marker(text) is not None and "里程" in text
        assert len(store.list_records(1)) == 2

    def test_filter_prompt_does_not_ask_km(self, store):
        item = store.add_item(1, OVERDUE)
        text, ask = record_done(store, 1, item.id, TODAY)
        assert ask and "里程" not in text

    def test_second_press_same_day_is_ignored(self, store):
        item = store.add_item(1, OVERDUE)
        record_done(store, 1, item.id, TODAY)
        text, ask = record_done(store, 1, item.id, TODAY)
        assert not ask and "已記錄" in text
        assert len(store.list_records(1)) == 2

    def test_unknown_item(self, store):
        text, ask = record_done(store, 1, 999, TODAY)
        assert not ask and "找不到" in text


class TestAddRecordDetails:
    def test_applies_km_cost_note(self, store):
        item = store.add_item(1, CAR)
        text, _ = record_done(store, 1, item.id, TODAY)
        rid = parse_record_marker(text)
        reply = add_record_details(store, 1, rid, "50,200 1800 原廠", TODAY)
        assert "已更新" in reply
        assert store.list_items(1)[0].last_km == 50200
        assert store.readings(item.vehicle_id)[-1] == Reading(TODAY, 50200)

    def test_km_going_backwards_is_rejected(self, store):
        item = store.add_item(1, CAR)
        rid = parse_record_marker(record_done(store, 1, item.id, TODAY)[0])
        reply = add_record_details(store, 1, rid, "39000", TODAY)
        assert "失敗" in reply
        assert store.list_items(1)[0].last_km is None

    def test_bad_text(self, store):
        item = store.add_item(1, CAR)
        rid = parse_record_marker(record_done(store, 1, item.id, TODAY)[0])
        assert "失敗" in add_record_details(store, 1, rid, "abc", TODAY)


class TestReportKm:
    def test_set_and_undo(self, store):
        item = store.add_item(1, CAR)
        assert "已記錄" in report_km(store, 1, ["45000"], TODAY)
        assert store.readings(item.vehicle_id)[-1] == Reading(TODAY, 45000)
        assert "已刪除" in report_km(store, 1, ["undo"], TODAY)
        assert store.readings(item.vehicle_id)[-1].km == 40000

    def test_backwards_rejected(self, store):
        store.add_item(1, CAR)
        assert "失敗" in report_km(store, 1, ["30000"], TODAY)

    def test_no_vehicle_yet(self, store):
        assert "失敗" in report_km(store, 1, ["100"], TODAY)


class TestHistoryAndList:
    def test_history_lists_records_with_details(self, store):
        item = store.add_item(1, CAR)
        rid = parse_record_marker(record_done(store, 1, item.id, TODAY)[0])
        add_record_details(store, 1, rid, "50000 1800 原廠", TODAY)
        text = history_text(store, 1, [])
        assert "機油" in text and "50,000 km" in text and "$1,800" in text and "原廠" in text

    def test_history_filter_by_name(self, store):
        store.add_item(1, CAR)
        store.add_item(1, OVERDUE)
        text = history_text(store, 1, ["機油"])
        assert "機油" in text and "RO" not in text

    def test_history_empty(self, store):
        assert "沒有" in history_text(store, 1, [])

    def test_list_entries_include_vehicle_and_km(self, store):
        item = store.add_item(1, CAR)
        [(item_id, text)] = list_entries(store, 1, TODAY)
        assert item_id == item.id and "車子" in text and "公里" in text


class TestDeletePrompt:
    def test_mentions_record_count(self, store):
        from homekeeper.service import delete_prompt
        item = store.add_item(1, CAR)
        record_done(store, 1, item.id, TODAY)
        text = delete_prompt(store, 1, item.id)
        assert "機油" in text and "2 筆" in text

    def test_other_chat(self, store):
        from homekeeper.service import delete_prompt
        item = store.add_item(1, CAR)
        assert delete_prompt(store, 2, item.id) is None
