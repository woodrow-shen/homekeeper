"""Mileage-based due logic: estimates, targets, and the 'whichever first' rule."""

from datetime import date, timedelta

import pytest

from homekeeper.core import (
    Item,
    Reading,
    Vehicle,
    check_new_reading,
    effective_due,
    estimate_km,
    items_needing_reminder,
    km_due_date,
    km_per_day,
    km_target,
    vehicles_needing_nudge,
)

TODAY = date(2026, 12, 11)


def d(days_ago):
    return TODAY - timedelta(days=days_ago)


def car_item(**kw):
    base = dict(
        id=1, chat_id=100, name="機油", interval_days=365, last_replaced=d(100),
        last_notified=None, interval_km=10000, last_km=40000, vehicle_id=5,
    )
    base.update(kw)
    return Item(**base)


class TestKmPerDay:
    def test_none_without_readings(self):
        assert km_per_day([]) is None

    def test_none_with_single_reading(self):
        assert km_per_day([Reading(d(10), 1000)]) is None

    def test_none_when_span_under_7_days(self):
        assert km_per_day([Reading(d(6), 1000), Reading(d(0), 1300)]) is None

    def test_rate_from_first_and_last(self):
        assert km_per_day([Reading(d(10), 1000), Reading(d(5), 1100), Reading(d(0), 1500)]) == 50

    def test_parked_car_gives_zero(self):
        assert km_per_day([Reading(d(30), 1000), Reading(d(0), 1000)]) == 0

    def test_only_recent_180_days_used(self):
        # An old reading from a different driving pattern is ignored.
        readings = [Reading(d(400), 0), Reading(d(20), 10000), Reading(d(0), 10200)]
        assert km_per_day(readings) == 10

    def test_unsorted_input(self):
        assert km_per_day([Reading(d(0), 1500), Reading(d(10), 1000)]) == 50


class TestEstimateKm:
    def test_none_without_readings(self):
        assert estimate_km([], TODAY) is None

    def test_latest_reading_when_no_rate(self):
        assert estimate_km([Reading(d(3), 1234)], TODAY) == (1234, False)

    def test_projects_with_rate(self):
        readings = [Reading(d(20), 1000), Reading(d(10), 1500)]
        assert estimate_km(readings, TODAY) == (2000, True)


class TestKmTarget:
    def test_last_km_plus_interval(self):
        assert km_target(car_item(), []) == 50000

    def test_none_without_interval_km(self):
        assert km_target(car_item(interval_km=None), []) is None

    def test_falls_back_to_reading_at_replacement_date(self):
        # User skipped entering km when marking done: use the odometer
        # reading at or before the replacement date.
        item = car_item(last_km=None, last_replaced=d(10))
        readings = [Reading(d(30), 38000), Reading(d(12), 39000), Reading(d(5), 39500)]
        assert km_target(item, readings) == 49000

    def test_none_when_no_km_known(self):
        assert km_target(car_item(last_km=None), []) is None


class TestKmDueDate:
    def test_projected_from_rate(self):
        # 100 km/day, latest 45000 at d(10), target 50000 -> 50 days later.
        readings = [Reading(d(20), 44000), Reading(d(10), 45000)]
        assert km_due_date(car_item(), readings) == d(10) + timedelta(days=50)

    def test_rounds_partial_day_up(self):
        readings = [Reading(d(20), 44000), Reading(d(10), 45000)]
        item = car_item(last_km=40050)  # target 50050 -> 50.5 days -> 51
        assert km_due_date(item, readings) == d(10) + timedelta(days=51)

    def test_reached_by_reported_reading(self):
        readings = [Reading(d(5), 49000), Reading(d(2), 50100)]
        assert km_due_date(car_item(), readings) == d(2)

    def test_none_without_rate_and_not_reached(self):
        assert km_due_date(car_item(), [Reading(d(2), 45000)]) is None

    def test_none_for_parked_car(self):
        readings = [Reading(d(30), 45000), Reading(d(0), 45000)]
        assert km_due_date(car_item(), readings) is None

    def test_none_without_km_target(self):
        assert km_due_date(car_item(interval_km=None), [Reading(d(2), 99999)]) is None


class TestEffectiveDue:
    def test_days_only(self):
        item = car_item(interval_km=None)
        assert effective_due(item, []) == d(100) + timedelta(days=365)

    def test_km_only_without_estimate_is_unknown(self):
        item = car_item(interval_days=None)
        assert effective_due(item, [Reading(d(2), 45000)]) is None

    def test_earlier_of_days_and_km_wins(self):
        readings = [Reading(d(20), 44000), Reading(d(10), 45000)]
        # km due d(10)+50 = d(-40); days due d(100)+365 = d(-265)
        assert effective_due(car_item(), readings) == d(-40)
        assert effective_due(car_item(interval_days=30), readings) == d(70)


class TestItemsNeedingReminderWithKm:
    def test_km_reached_triggers_even_if_days_not_due(self):
        item = car_item()
        readings = {5: [Reading(d(1), 50500)]}
        assert items_needing_reminder([item], TODAY, readings) == [item]

    def test_km_not_reached_and_days_not_due(self):
        item = car_item()
        assert items_needing_reminder([item], TODAY, {5: [Reading(d(1), 45000)]}) == []

    def test_works_without_readings_map(self):
        assert items_needing_reminder([car_item(interval_days=10)], TODAY) == [car_item(interval_days=10)]


class TestCheckNewReading:
    READINGS = [Reading(d(20), 1000), Reading(d(10), 2000)]

    def test_accepts_increasing(self):
        check_new_reading(self.READINGS, TODAY, 2500)

    def test_accepts_equal(self):
        check_new_reading(self.READINGS, TODAY, 2000)

    def test_rejects_lower_than_earlier(self):
        with pytest.raises(ValueError):
            check_new_reading(self.READINGS, TODAY, 1999)

    def test_rejects_higher_than_later(self):
        # Backdated entry (e.g. last_km from the form) must fit between readings.
        with pytest.raises(ValueError):
            check_new_reading(self.READINGS, d(15), 2100)

    def test_accepts_backdated_in_between(self):
        check_new_reading(self.READINGS, d(15), 1500)


class TestVehiclesNeedingNudge:
    def v(self, last_nudged=None):
        return Vehicle(id=5, chat_id=100, name="車子", last_nudged=last_nudged)

    def test_stale_reading_nudges(self):
        assert vehicles_needing_nudge([self.v()], {5: [Reading(d(30), 1)]}, {5}, TODAY) == [self.v()]

    def test_recent_reading_does_not(self):
        assert vehicles_needing_nudge([self.v()], {5: [Reading(d(29), 1)]}, {5}, TODAY) == []

    def test_no_readings_nudges(self):
        assert vehicles_needing_nudge([self.v()], {}, {5}, TODAY) == [self.v()]

    def test_recently_nudged_does_not(self):
        v = self.v(last_nudged=d(3))
        assert vehicles_needing_nudge([v], {5: [Reading(d(60), 1)]}, {5}, TODAY) == []

    def test_vehicle_without_km_items_is_skipped(self):
        assert vehicles_needing_nudge([self.v()], {}, set(), TODAY) == []
