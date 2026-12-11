"""Pure domain logic: no Telegram or database imports, so it is easy to test."""

import json
import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

MAX_NAME_LEN = 50
MAX_VEHICLE_LEN = 20
MAX_NOTE_LEN = 100
MAX_INTERVAL_DAYS = 3650
MAX_INTERVAL_KM = 1_000_000
MAX_ODOMETER_KM = 10_000_000

# Odometer estimate: only recent readings reflect the current driving
# pattern, and a span under a week is too noisy to extrapolate from.
RATE_WINDOW_DAYS = 180
MIN_RATE_SPAN_DAYS = 7
NUDGE_EVERY_DAYS = 30


@dataclass(frozen=True)
class NewItem:
    name: str
    interval_days: int | None
    last_replaced: date
    interval_km: int | None = None
    last_km: int | None = None
    vehicle: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class Item:
    id: int
    chat_id: int
    name: str
    interval_days: int | None
    last_replaced: date
    last_notified: date | None
    interval_km: int | None = None
    last_km: int | None = None
    vehicle_id: int | None = None
    note: str | None = None


@dataclass(frozen=True)
class Vehicle:
    id: int
    chat_id: int
    name: str
    last_nudged: date | None


@dataclass(frozen=True)
class Reading:
    date: date
    km: int


@dataclass(frozen=True)
class Record:
    id: int
    item_id: int
    date: date
    km: int | None
    cost: int | None
    note: str | None


# --- due logic -------------------------------------------------------------


def next_due(item: Item) -> date | None:
    """Due date by time alone, or None for a km-only item."""
    if item.interval_days is None:
        return None
    return item.last_replaced + timedelta(days=item.interval_days)


def _recent(readings: list[Reading]) -> list[Reading]:
    if not readings:
        return []
    ordered = sorted(readings, key=lambda r: (r.date, r.km))
    cutoff = ordered[-1].date - timedelta(days=RATE_WINDOW_DAYS)
    return [r for r in ordered if r.date >= cutoff]


def km_per_day(readings: list[Reading]) -> float | None:
    """Average daily distance over recent readings, or None if not enough data."""
    recent = _recent(readings)
    if len(recent) < 2:
        return None
    span = (recent[-1].date - recent[0].date).days
    if span < MIN_RATE_SPAN_DAYS:
        return None
    return max(0, recent[-1].km - recent[0].km) / span


def estimate_km(readings: list[Reading], today: date) -> tuple[int, bool] | None:
    """(km, is_estimate) for today: latest reading projected by the rate."""
    if not readings:
        return None
    latest = max(readings, key=lambda r: (r.date, r.km))
    rate = km_per_day(readings)
    if not rate:
        return latest.km, False
    days = max(0, (today - latest.date).days)
    return round(latest.km + rate * days), True


def km_target(item: Item, readings: list[Reading]) -> int | None:
    """Odometer value at which the item is due.

    If km was not entered when the item was replaced, fall back to the last
    reading on or before that date, so skipping the prompt does not silently
    switch off mileage tracking.
    """
    if item.interval_km is None:
        return None
    base = item.last_km
    if base is None:
        before = [r for r in readings if r.date <= item.last_replaced]
        if not before:
            return None
        base = max(before, key=lambda r: (r.date, r.km)).km
    return base + item.interval_km


def km_due_date(item: Item, readings: list[Reading]) -> date | None:
    target = km_target(item, readings)
    if target is None or not readings:
        return None
    ordered = sorted(readings, key=lambda r: (r.date, r.km))
    reached = [r for r in ordered if r.km >= target]
    if reached:
        return reached[0].date
    rate = km_per_day(readings)
    if not rate:
        return None  # No estimate yet, or the car is parked.
    latest = ordered[-1]
    return latest.date + timedelta(days=math.ceil((target - latest.km) / rate))


def effective_due(item: Item, readings: list[Reading]) -> date | None:
    """Whichever comes first: the time limit or the (estimated) km limit."""
    candidates = [d for d in (next_due(item), km_due_date(item, readings)) if d is not None]
    return min(candidates) if candidates else None


def items_needing_reminder(
    items: list[Item], today: date, readings_by_vehicle: Mapping[int, list[Reading]] | None = None
) -> list[Item]:
    """Due or overdue items not yet reminded today.

    Overdue items are reminded once per day until marked replaced, and the
    last_notified check keeps a restart on the same day from double-sending.
    """
    readings_by_vehicle = readings_by_vehicle or {}
    result = []
    for item in items:
        due = effective_due(item, readings_by_vehicle.get(item.vehicle_id, []))
        if due is not None and due <= today and item.last_notified != today:
            result.append(item)
    return result


def check_new_reading(readings: list[Reading], when: date, km: int) -> None:
    """Odometers only go up: a new reading must fit between its neighbours.

    One typo would otherwise corrupt every estimate for that vehicle.
    """
    before = [r.km for r in readings if r.date <= when]
    after = [r.km for r in readings if r.date > when]
    if before and km < max(before):
        raise ValueError(f"里程不能小於之前的紀錄 {max(before):,} 公里")
    if after and km > min(after):
        raise ValueError(f"里程不能大於之後的紀錄 {min(after):,} 公里")


def vehicles_needing_nudge(
    vehicles: list[Vehicle],
    readings_by_vehicle: Mapping[int, list[Reading]],
    vehicle_ids_with_km_items: Collection[int],
    today: date,
) -> list[Vehicle]:
    """Vehicles whose odometer has not been reported, nor nudged, for 30 days."""
    result = []
    for v in vehicles:
        if v.id not in vehicle_ids_with_km_items:
            continue
        dates = [r.date for r in readings_by_vehicle.get(v.id, [])]
        if v.last_nudged:
            dates.append(v.last_nudged)
        if not dates or (today - max(dates)).days >= NUDGE_EVERY_DAYS:
            result.append(v)
    return result


# --- input parsing -----------------------------------------------------------


def parse_int(value, field: str, lo: int, hi: int) -> int:
    """Accept an int or a digit string (commas allowed); reject bool/float."""
    if isinstance(value, bool):
        raise ValueError(f"{field}必須是整數")
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        if not s.isdigit():
            raise ValueError(f"{field}必須是整數")
        value = int(s)
    if not isinstance(value, int):
        raise ValueError(f"{field}必須是整數")
    if not lo <= value <= hi:
        raise ValueError(f"{field}需介於 {lo:,} 到 {hi:,}")
    return value


def _optional(data: dict, key: str):
    value = data.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def _optional_text(data: dict, key: str, field: str, max_len: int) -> str | None:
    value = _optional(data, key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field}格式錯誤")
    value = value.strip()
    if len(value) > max_len:
        raise ValueError(f"{field}最多 {max_len} 字")
    return value


def parse_webapp_payload(raw: str, today: date) -> NewItem:
    """Validate JSON sent by the Mini App form. The payload is untrusted input.

    Optional fields may be missing or "" (older cached forms send none of them).
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError("資料格式錯誤") from e
    if not isinstance(data, dict):
        raise ValueError("資料格式錯誤")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("請填寫名稱")
    name = name.strip()
    if len(name) > MAX_NAME_LEN:
        raise ValueError(f"名稱最多 {MAX_NAME_LEN} 字")

    vehicle = _optional_text(data, "vehicle", "車輛名稱", MAX_VEHICLE_LEN)
    note = _optional_text(data, "note", "備註", MAX_NOTE_LEN)

    days = _optional(data, "interval_days")
    days = None if days is None else parse_int(days, "更換週期（天）", 1, MAX_INTERVAL_DAYS)
    km = _optional(data, "interval_km")
    km = None if km is None else parse_int(km, "更換週期（公里）", 1, MAX_INTERVAL_KM)
    last_km = _optional(data, "last_km")
    last_km = None if last_km is None else parse_int(last_km, "上次更換里程", 0, MAX_ODOMETER_KM)

    if days is None and km is None:
        raise ValueError("請至少填寫天數或公里其中一種週期")
    if (km is not None or last_km is not None) and vehicle is None:
        raise ValueError("使用里程時請填寫車輛")

    raw_date = data.get("last_replaced")
    if raw_date in (None, ""):
        last_replaced = today
    else:
        try:
            last_replaced = date.fromisoformat(str(raw_date))
        except ValueError as e:
            raise ValueError("上次更換日期格式錯誤") from e
        if last_replaced > today:
            raise ValueError("上次更換日期不能是未來")

    return NewItem(
        name=name, interval_days=days, last_replaced=last_replaced,
        interval_km=km, last_km=last_km, vehicle=vehicle, note=note,
    )
