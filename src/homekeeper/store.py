"""SQLite persistence for tracked items."""

import sqlite3
from datetime import date
from pathlib import Path

from homekeeper.core import Item, NewItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    interval_days INTEGER NOT NULL,
    last_replaced TEXT NOT NULL,
    last_notified TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_chat ON items(chat_id);
"""

COLUMNS = "id, chat_id, name, interval_days, last_replaced, last_notified"


def _row_to_item(row: tuple) -> Item:
    id_, chat_id, name, interval, replaced, notified = row
    return Item(
        id=id_,
        chat_id=chat_id,
        name=name,
        interval_days=interval,
        last_replaced=date.fromisoformat(replaced),
        last_notified=date.fromisoformat(notified) if notified else None,
    )


class Store:
    def __init__(self, path: str | Path):
        self._conn = sqlite3.connect(path)
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    def _get(self, item_id: int) -> Item | None:
        row = self._conn.execute(f"SELECT {COLUMNS} FROM items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_item(row) if row else None

    def add_item(self, chat_id: int, new: NewItem) -> Item:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO items (chat_id, name, interval_days, last_replaced) VALUES (?, ?, ?, ?)",
                (chat_id, new.name, new.interval_days, new.last_replaced.isoformat()),
            )
        return self._get(cur.lastrowid)

    def list_items(self, chat_id: int) -> list[Item]:
        rows = self._conn.execute(
            f"SELECT {COLUMNS} FROM items WHERE chat_id = ? ORDER BY id", (chat_id,)
        ).fetchall()
        return [_row_to_item(r) for r in rows]

    def all_items(self) -> list[Item]:
        rows = self._conn.execute(f"SELECT {COLUMNS} FROM items ORDER BY id").fetchall()
        return [_row_to_item(r) for r in rows]

    def mark_replaced(self, item_id: int, chat_id: int, when: date) -> Item | None:
        """Reset the cycle. Scoped by chat_id so one chat cannot touch another's items."""
        with self._conn:
            cur = self._conn.execute(
                "UPDATE items SET last_replaced = ?, last_notified = NULL WHERE id = ? AND chat_id = ?",
                (when.isoformat(), item_id, chat_id),
            )
        return self._get(item_id) if cur.rowcount else None

    def mark_notified(self, item_id: int, when: date) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE items SET last_notified = ? WHERE id = ?", (when.isoformat(), item_id)
            )

    def delete_item(self, item_id: int, chat_id: int) -> bool:
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM items WHERE id = ? AND chat_id = ?", (item_id, chat_id)
            )
        return cur.rowcount > 0
