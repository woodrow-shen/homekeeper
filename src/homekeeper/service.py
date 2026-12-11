"""Use cases between Telegram and the store, kept free of Telegram types for testing."""

import logging
from collections.abc import Awaitable, Callable, Collection
from datetime import date

from homekeeper.core import Item, items_needing_reminder, parse_webapp_payload
from homekeeper.messages import format_status, reminder_text
from homekeeper.store import Store

log = logging.getLogger(__name__)

Sender = Callable[[Item, str], Awaitable[None]]


async def send_due_reminders(
    store: Store, allowed_chat_ids: Collection[int], today: date, send: Sender
) -> None:
    """Send each due reminder; mark notified only after a successful send,
    so a failed send is retried on the next run."""
    for item in items_needing_reminder(store.all_items(), today):
        if item.chat_id not in allowed_chat_ids:
            continue
        try:
            await send(item, reminder_text(item, today))
        except Exception:
            log.exception("failed to remind item %s", item.id)
            continue
        store.mark_notified(item.id, today)


def add_from_payload(store: Store, chat_id: int, raw: str, today: date) -> str:
    """Validate a Mini App payload, store it, and return the reply text."""
    try:
        new = parse_webapp_payload(raw, today)
    except ValueError as e:
        return f"新增失敗：{e}"
    item = store.add_item(chat_id, new)
    return f"已新增，每 {item.interval_days} 天更換\n{format_status(item, today)}"
