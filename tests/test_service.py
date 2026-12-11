import asyncio
from datetime import date

import pytest

from homekeeper.core import NewItem
from homekeeper.service import add_from_payload, send_due_reminders
from homekeeper.store import Store

TODAY = date(2026, 12, 11)
OVERDUE = NewItem(name="RO", interval_days=10, last_replaced=date(2026, 11, 1))
FUTURE = NewItem(name="AC", interval_days=90, last_replaced=date(2026, 12, 1))


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


class FakeSender:
    def __init__(self, fail_for=()):
        self.sent = []
        self.fail_for = set(fail_for)

    async def __call__(self, item, text):
        if item.id in self.fail_for:
            raise RuntimeError("network down")
        self.sent.append((item.chat_id, item.id, text))


def run(store, allowed, sender):
    return asyncio.run(send_due_reminders(store, allowed, TODAY, sender))


def test_sends_due_and_marks_notified(store):
    due = store.add_item(1, OVERDUE)
    store.add_item(1, FUTURE)
    sender = FakeSender()
    run(store, {1}, sender)
    assert [s[1] for s in sender.sent] == [due.id]
    assert store.list_items(1)[0].last_notified == TODAY


def test_second_run_same_day_sends_nothing(store):
    store.add_item(1, OVERDUE)
    run(store, {1}, FakeSender())
    sender = FakeSender()
    run(store, {1}, sender)
    assert sender.sent == []


def test_failed_send_is_not_marked_and_others_continue(store):
    a = store.add_item(1, OVERDUE)
    b = store.add_item(1, OVERDUE)
    sender = FakeSender(fail_for={a.id})
    run(store, {1}, sender)
    assert [s[1] for s in sender.sent] == [b.id]
    by_id = {i.id: i for i in store.list_items(1)}
    assert by_id[a.id].last_notified is None
    assert by_id[b.id].last_notified == TODAY


def test_non_allowlisted_chat_is_skipped(store):
    store.add_item(2, OVERDUE)
    sender = FakeSender()
    run(store, {1}, sender)
    assert sender.sent == []


def test_add_from_valid_payload_stores_item(store):
    reply = add_from_payload(store, 1, '{"name":"RO","interval_days":90,"last_replaced":"2026-12-01"}', TODAY)
    assert "已新增" in reply
    assert len(store.list_items(1)) == 1


def test_add_from_invalid_payload_stores_nothing(store):
    reply = add_from_payload(store, 1, '{"name":"","interval_days":90}', TODAY)
    assert reply.startswith("新增失敗")
    assert store.list_items(1) == []
