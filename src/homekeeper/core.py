"""Pure domain logic: no Telegram or database imports, so it is easy to test."""

import json
from dataclasses import dataclass
from datetime import date, timedelta

MAX_NAME_LEN = 50
MAX_INTERVAL_DAYS = 3650


@dataclass(frozen=True)
class NewItem:
    name: str
    interval_days: int
    last_replaced: date


@dataclass(frozen=True)
class Item:
    id: int
    chat_id: int
    name: str
    interval_days: int
    last_replaced: date
    last_notified: date | None


def next_due(item: Item) -> date:
    return item.last_replaced + timedelta(days=item.interval_days)


def items_needing_reminder(items: list[Item], today: date) -> list[Item]:
    """Due or overdue items not yet reminded today.

    Overdue items are reminded once per day until marked replaced, and the
    last_notified check keeps a restart on the same day from double-sending.
    """
    return [i for i in items if next_due(i) <= today and i.last_notified != today]


def parse_webapp_payload(raw: str, today: date) -> NewItem:
    """Validate JSON sent by the Mini App form. The payload is untrusted input."""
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

    interval = data.get("interval_days")
    # bool is a subclass of int, so reject it explicitly.
    if isinstance(interval, bool):
        raise ValueError("更換週期必須是整數天數")
    if isinstance(interval, str) and interval.strip().isdigit():
        interval = int(interval.strip())
    if not isinstance(interval, int):
        raise ValueError("更換週期必須是整數天數")
    if not 1 <= interval <= MAX_INTERVAL_DAYS:
        raise ValueError(f"更換週期需介於 1 到 {MAX_INTERVAL_DAYS} 天")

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

    return NewItem(name=name, interval_days=interval, last_replaced=last_replaced)
