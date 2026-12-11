import json
from datetime import date

import pytest

from homekeeper.core import (
    Item,
    NewItem,
    items_needing_reminder,
    next_due,
    parse_webapp_payload,
)

TODAY = date(2026, 12, 11)


def make_item(**kw):
    base = dict(
        id=1,
        chat_id=100,
        name="RO filter",
        interval_days=180,
        last_replaced=date(2026, 6, 1),
        last_notified=None,
    )
    base.update(kw)
    return Item(**base)


class TestNextDue:
    def test_adds_interval_to_last_replaced(self):
        assert next_due(make_item()) == date(2026, 11, 28)


class TestItemsNeedingReminder:
    def test_due_today_is_included(self):
        item = make_item(last_replaced=date(2026, 12, 1), interval_days=10)
        assert items_needing_reminder([item], TODAY) == [item]

    def test_overdue_is_included(self):
        item = make_item()  # due 2026-11-28
        assert items_needing_reminder([item], TODAY) == [item]

    def test_not_yet_due_is_excluded(self):
        item = make_item(last_replaced=date(2026, 12, 1), interval_days=30)
        assert items_needing_reminder([item], TODAY) == []

    def test_already_notified_today_is_excluded(self):
        # Prevents double-sending when the bot restarts on the same day.
        item = make_item(last_notified=TODAY)
        assert items_needing_reminder([item], TODAY) == []

    def test_notified_yesterday_is_included_again(self):
        # Overdue items nag once per day until marked replaced.
        item = make_item(last_notified=date(2026, 12, 10))
        assert items_needing_reminder([item], TODAY) == [item]


class TestParseWebappPayload:
    def payload(self, **kw):
        data = {"name": "RO filter", "interval_days": 180, "last_replaced": "2026-12-01"}
        data.update(kw)
        return json.dumps(data)

    def test_valid_payload(self):
        assert parse_webapp_payload(self.payload(), TODAY) == NewItem(
            name="RO filter", interval_days=180, last_replaced=date(2026, 12, 1)
        )

    def test_name_is_stripped(self):
        assert parse_webapp_payload(self.payload(name="  RO  "), TODAY).name == "RO"

    def test_missing_last_replaced_defaults_to_today(self):
        raw = json.dumps({"name": "RO", "interval_days": 90})
        assert parse_webapp_payload(raw, TODAY).last_replaced == TODAY

    def test_interval_given_as_numeric_string_is_accepted(self):
        assert parse_webapp_payload(self.payload(interval_days="90"), TODAY).interval_days == 90

    @pytest.mark.parametrize(
        "raw",
        [
            "not json",
            "[]",
            json.dumps({"interval_days": 90}),
            json.dumps({"name": "", "interval_days": 90}),
            json.dumps({"name": "   ", "interval_days": 90}),
            json.dumps({"name": "x" * 51, "interval_days": 90}),
            json.dumps({"name": "RO"}),
            json.dumps({"name": "RO", "interval_days": 0}),
            json.dumps({"name": "RO", "interval_days": 3651}),
            json.dumps({"name": "RO", "interval_days": 1.5}),
            json.dumps({"name": "RO", "interval_days": True}),
            json.dumps({"name": "RO", "interval_days": "abc"}),
            json.dumps({"name": "RO", "interval_days": 90, "last_replaced": "2026-13-01"}),
            json.dumps({"name": "RO", "interval_days": 90, "last_replaced": "2026-12-12"}),
        ],
    )
    def test_invalid_payload_raises(self, raw):
        with pytest.raises(ValueError):
            parse_webapp_payload(raw, TODAY)
