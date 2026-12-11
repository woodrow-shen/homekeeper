"""User-facing text and callback-data parsing (pure, testable)."""

from datetime import date

from homekeeper.core import Item, next_due

ACTIONS = ("done", "del")


def format_status(item: Item, today: date) -> str:
    due = next_due(item)
    delta = (due - today).days
    if delta > 0:
        return f"{item.name}：還有 {delta} 天（{due.isoformat()}）"
    if delta == 0:
        return f"{item.name}：今天到期"
    return f"{item.name}：已逾期 {-delta} 天（{due.isoformat()}）"


def reminder_text(item: Item, today: date) -> str:
    return f"該更換了！\n{format_status(item, today)}\n換好後請按下方按鈕。"


def parse_callback(data: str | None) -> tuple[str, int] | None:
    """Parse 'action:id'. Callback data comes from the client, so validate it."""
    if not data:
        return None
    parts = data.split(":")
    if len(parts) != 2 or parts[0] not in ACTIONS or not parts[1].isdigit():
        return None
    return parts[0], int(parts[1])
