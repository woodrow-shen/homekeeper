"""Untrusted input: form payload with vehicle fields, reply lines, /km args."""

import json
from datetime import date

import pytest

from homekeeper.core import NewItem, parse_webapp_payload
from homekeeper.messages import (
    parse_km_args,
    parse_record_marker,
    parse_record_reply,
    record_prompt,
)

TODAY = date(2026, 12, 11)


def payload(**kw):
    return json.dumps(kw)


class TestPayloadVehicleFields:
    def test_full_car_payload(self):
        raw = payload(name="機油", interval_days=365, interval_km=10000,
                      last_replaced="2026-06-01", last_km="40,000", vehicle=" 車子 ",
                      note="0W-16")
        assert parse_webapp_payload(raw, TODAY) == NewItem(
            name="機油", interval_days=365, last_replaced=date(2026, 6, 1),
            interval_km=10000, last_km=40000, vehicle="車子", note="0W-16",
        )

    def test_km_only_is_allowed(self):
        raw = payload(name="輪胎對調", interval_km=10000, vehicle="車子")
        item = parse_webapp_payload(raw, TODAY)
        assert (item.interval_days, item.interval_km) == (None, 10000)

    def test_empty_strings_mean_absent(self):
        # The form sends "" for untouched optional fields.
        raw = payload(name="RO", interval_days=90, interval_km="", last_km="",
                      vehicle="", note="")
        assert parse_webapp_payload(raw, TODAY) == NewItem(
            name="RO", interval_days=90, last_replaced=TODAY)

    def test_old_payload_shape_still_accepted(self):
        # Telegram may serve a cached copy of the previous form.
        raw = payload(name="RO", interval_days=90, last_replaced="2026-12-01")
        assert parse_webapp_payload(raw, TODAY).interval_days == 90

    @pytest.mark.parametrize("fields", [
        dict(name="RO"),                                        # no interval at all
        dict(name="x", interval_km=10000),                      # km needs a vehicle
        dict(name="x", interval_days=90, last_km=100),          # last_km needs a vehicle
        dict(name="x", interval_km=0, vehicle="車子"),
        dict(name="x", interval_km=1_000_001, vehicle="車子"),
        dict(name="x", interval_km=10000, vehicle="車子", last_km=-1),
        dict(name="x", interval_km=10000, vehicle="車子", last_km="abc"),
        dict(name="x", interval_days=90, vehicle="車" * 21),
        dict(name="x", interval_days=90, note="n" * 101),
        dict(name="x", interval_days=90, vehicle=5),
    ])
    def test_invalid(self, fields):
        with pytest.raises(ValueError):
            parse_webapp_payload(payload(**fields), TODAY)


class TestRecordReply:
    def test_km_cost_note(self):
        assert parse_record_reply("45230 1800 原廠 機油", with_km=True) == (45230, 1800, "原廠 機油")

    def test_commas_in_numbers(self):
        assert parse_record_reply("45,230 1,800", with_km=True) == (45230, 1800, None)

    def test_dash_skips_field(self):
        assert parse_record_reply("- 1800", with_km=True) == (None, 1800, None)
        assert parse_record_reply("45230 - 備註", with_km=True) == (45230, None, "備註")

    def test_single_dash_skips_all(self):
        assert parse_record_reply("-", with_km=True) == (None, None, None)

    def test_without_km(self):
        assert parse_record_reply("650 濾心組", with_km=False) == (None, 650, "濾心組")

    @pytest.mark.parametrize("text", ["", "abc", "45230 abc", "-1", "45230 -5", "1 2 " + "n" * 101])
    def test_invalid(self, text):
        with pytest.raises(ValueError):
            parse_record_reply(text, with_km=True)


class TestRecordMarker:
    def test_round_trip(self):
        assert parse_record_marker(record_prompt(42, item_name="機油", with_km=True)) == 42

    def test_absent(self):
        assert parse_record_marker("hello") is None
        assert parse_record_marker(None) is None


class TestKmArgs:
    def test_name_and_km(self):
        assert parse_km_args(["車子", "45,230"], ["車子", "機車"]) == ("set", "車子", 45230)

    def test_single_vehicle_may_omit_name(self):
        assert parse_km_args(["45230"], ["車子"]) == ("set", "車子", 45230)

    def test_undo(self):
        assert parse_km_args(["undo", "車子"], ["車子", "機車"]) == ("undo", "車子")
        assert parse_km_args(["undo"], ["車子"]) == ("undo", "車子")

    @pytest.mark.parametrize("args,names", [
        ([], ["車子"]),
        (["45230"], ["車子", "機車"]),   # ambiguous
        (["45230"], []),                # no vehicles yet
        (["船", "100"], ["車子"]),       # unknown vehicle
        (["車子", "abc"], ["車子"]),
        (["車子", "-5"], ["車子"]),
        (["車子", "1", "2"], ["車子"]),
    ])
    def test_invalid(self, args, names):
        with pytest.raises(ValueError):
            parse_km_args(args, names)
