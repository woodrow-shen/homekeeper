from datetime import date

import pytest

from homekeeper.core import Item
from homekeeper.messages import format_status, parse_callback, reminder_text

TODAY = date(2026, 12, 11)


def make_item(replaced, interval=10, name="RO"):
    return Item(id=7, chat_id=1, name=name, interval_days=interval,
                last_replaced=replaced, last_notified=None)


class TestFormatStatus:
    def test_future(self):
        assert format_status(make_item(date(2026, 12, 8)), TODAY) == "RO：還有 7 天（2026-12-18）"

    def test_due_today(self):
        assert format_status(make_item(date(2026, 12, 1)), TODAY) == "RO：今天到期"

    def test_overdue(self):
        assert format_status(make_item(date(2026, 11, 28)), TODAY) == "RO：已逾期 3 天（2026-12-08）"


def test_reminder_text_mentions_name_and_status():
    text = reminder_text(make_item(date(2026, 11, 28)), TODAY)
    assert "RO" in text and "已逾期 3 天" in text


class TestParseCallback:
    def test_valid(self):
        assert parse_callback("done:42") == ("done", 42)
        assert parse_callback("del:3") == ("del", 3)

    @pytest.mark.parametrize("data", [None, "", "done", "done:", "done:x", "evil:1", "done:-1", "done:1:2"])
    def test_invalid(self, data):
        assert parse_callback(data) is None
