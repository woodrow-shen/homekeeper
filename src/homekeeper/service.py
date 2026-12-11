"""Use cases between Telegram and the store, kept free of Telegram types for testing."""

import logging
from collections.abc import Awaitable, Callable, Collection, Sequence
from datetime import date

from homekeeper.core import (
    Item,
    check_new_reading,
    items_needing_reminder,
    parse_webapp_payload,
    vehicles_needing_nudge,
)
from homekeeper.messages import (
    format_history,
    format_status,
    nudge_text,
    parse_km_args,
    parse_record_reply,
    record_prompt,
    reminder_text,
)
from homekeeper.store import Store

log = logging.getLogger(__name__)

# send(chat_id, text, item_id): item_id is set for item reminders (so the
# bot can attach a "done" button) and None for odometer nudges.
Sender = Callable[[int, str, int | None], Awaitable[None]]

HISTORY_LIMIT = 10


def _context(store: Store, item: Item) -> tuple[list, str | None]:
    """Readings and vehicle name for an item (empty/None if it has no vehicle)."""
    if item.vehicle_id is None:
        return [], None
    name = next((v.name for v in store.list_vehicles(item.chat_id) if v.id == item.vehicle_id), None)
    return store.readings(item.vehicle_id), name


def item_status(store: Store, item: Item, today: date) -> str:
    readings, vname = _context(store, item)
    return format_status(item, today, readings, vname)


async def send_due_reminders(store: Store, allowed_chat_ids: Collection[int], today: date, send: Sender) -> None:
    """Send due reminders and odometer nudges. Each is marked sent only after
    a successful send, so a failed send is retried on the next run."""
    vehicles = store.all_vehicles()
    names = {v.id: v.name for v in vehicles}
    readings = {v.id: store.readings(v.id) for v in vehicles}
    items = store.all_items()

    for item in items_needing_reminder(items, today, readings):
        if item.chat_id not in allowed_chat_ids:
            continue
        text = reminder_text(item, today, readings.get(item.vehicle_id, []), names.get(item.vehicle_id))
        try:
            await send(item.chat_id, text, item.id)
        except Exception:
            log.exception("failed to remind item %s", item.id)
            continue
        store.mark_notified(item.id, today)

    km_vehicle_ids = {i.vehicle_id for i in items if i.interval_km is not None and i.vehicle_id is not None}
    for v in vehicles_needing_nudge(vehicles, readings, km_vehicle_ids, today):
        if v.chat_id not in allowed_chat_ids:
            continue
        try:
            await send(v.chat_id, nudge_text(v.name), None)
        except Exception:
            log.exception("failed to nudge vehicle %s", v.id)
            continue
        store.mark_nudged(v.id, today)


def add_from_payload(store: Store, chat_id: int, raw: str, today: date) -> str:
    """Validate a Mini App payload, store it, and return the reply text."""
    try:
        new = parse_webapp_payload(raw, today)
        if new.vehicle and new.last_km is not None:
            existing = store.find_vehicle(chat_id, new.vehicle)
            if existing:
                check_new_reading(store.readings(existing.id), new.last_replaced, new.last_km)
    except ValueError as e:
        return f"新增失敗：{e}"
    item = store.add_item(chat_id, new)
    return f"已新增\n{item_status(store, item, today)}"


def record_done(store: Store, chat_id: int, item_id: int, today: date) -> tuple[str, bool]:
    """Handle a 已更換 tap. Returns (text, asks_for_details).

    A second tap on the same day (e.g. on an old reminder message) is ignored,
    so stale buttons cannot create duplicate records.
    """
    item = store.get_item(item_id, chat_id)
    if item is None:
        return "找不到此項目", False
    if store.has_record_on(item.id, today):
        return f"今天已記錄過「{item.name}」的更換", False
    rec = store.mark_replaced(item.id, chat_id, today)
    return record_prompt(rec.id, item.name, with_km=item.vehicle_id is not None), True


def add_record_details(store: Store, chat_id: int, record_id: int, text: str, today: date) -> str:
    rec = store.get_record(record_id, chat_id)
    if rec is None:
        return "找不到這筆紀錄"
    item = store.get_item(rec.item_id, chat_id)
    with_km = item.vehicle_id is not None
    try:
        km, cost, note = parse_record_reply(text, with_km)
        if km is not None:
            check_new_reading(store.readings(item.vehicle_id), rec.date, km)
    except ValueError as e:
        return f"更新失敗：{e}"
    store.update_record(record_id, chat_id, km=km, cost=cost, note=note)
    item = store.get_item(item.id, chat_id)
    return f"已更新紀錄 #{record_id}\n{item_status(store, item, today)}"


def report_km(store: Store, chat_id: int, args: Sequence[str], today: date) -> str:
    vehicles = store.list_vehicles(chat_id)
    try:
        parsed = parse_km_args(args, [v.name for v in vehicles])
        vehicle = next(v for v in vehicles if v.name == parsed[1])
        if parsed[0] == "undo":
            removed = store.delete_last_reading(vehicle.id)
            if removed is None:
                return f"「{vehicle.name}」沒有可刪除的里程紀錄"
            return f"已刪除「{vehicle.name}」{removed.date.isoformat()} 的 {removed.km:,} 公里"
        km = parsed[2]
        check_new_reading(store.readings(vehicle.id), today, km)
    except ValueError as e:
        return f"記錄失敗：{e}"
    store.add_reading(vehicle.id, today, km)
    return f"已記錄「{vehicle.name}」里程 {km:,} 公里"


def history_text(store: Store, chat_id: int, args: Sequence[str]) -> str:
    query = " ".join(args).strip()
    if not query:
        rows = store.list_records(chat_id, limit=HISTORY_LIMIT)
        return format_history(rows) if rows else "還沒有任何保養紀錄"
    rows = [r for r in store.list_records(chat_id, limit=1000) if query in r[1]][:HISTORY_LIMIT]
    return format_history(rows) if rows else f"找不到「{query}」的紀錄"


def list_entries(store: Store, chat_id: int, today: date) -> list[tuple[int, str]]:
    return [(item.id, item_status(store, item, today)) for item in store.list_items(chat_id)]


def delete_prompt(store: Store, chat_id: int, item_id: int) -> str | None:
    item = store.get_item(item_id, chat_id)
    if item is None:
        return None
    n = store.count_records(item.id)
    return f"確定要刪除「{item.name}」和它的 {n} 筆保養紀錄嗎？"
