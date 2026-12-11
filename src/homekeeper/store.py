"""SQLite persistence: items, vehicles, odometer readings, and history records."""

import sqlite3
from datetime import date
from pathlib import Path

from homekeeper.core import Item, NewItem, Reading, Record, Vehicle

SCHEMA_VERSION = 2

TABLES_V2 = """
CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    last_nudged TEXT,
    UNIQUE (chat_id, name)
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    interval_days INTEGER,
    interval_km INTEGER,
    last_replaced TEXT NOT NULL,
    last_km INTEGER,
    vehicle_id INTEGER REFERENCES vehicles(id),
    note TEXT,
    last_notified TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_chat ON items(chat_id);
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    km INTEGER,
    cost INTEGER,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_records_item ON records(item_id);
CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    date TEXT NOT NULL,
    km INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_readings_vehicle ON readings(vehicle_id);
"""

ITEM_COLS = ("id, chat_id, name, interval_days, last_replaced, last_notified, "
             "interval_km, last_km, vehicle_id, note")
RECORD_COLS = "r.id, r.item_id, r.date, r.km, r.cost, r.note"


def _d(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _item(row: tuple) -> Item:
    id_, chat, name, days, replaced, notified, km, last_km, vid, note = row
    return Item(id=id_, chat_id=chat, name=name, interval_days=days,
                last_replaced=_d(replaced), last_notified=_d(notified),
                interval_km=km, last_km=last_km, vehicle_id=vid, note=note)


def _record(row: tuple) -> Record:
    id_, item_id, d, km, cost, note = row
    return Record(id=id_, item_id=item_id, date=_d(d), km=km, cost=cost, note=note)


class Store:
    def __init__(self, path: str | Path):
        # isolation_level=None: transactions are explicit, so the migration
        # below runs as one unit and cannot leave a half-rebuilt table.
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        self._conn.close()

    def _tx(self):
        return _Tx(self._conn)

    # --- schema ---------------------------------------------------------

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        has_items = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='items'"
        ).fetchone()
        with self._tx():
            if has_items and version < 2:
                # v1 had interval_days NOT NULL, which ALTER TABLE cannot
                # relax, so rebuild the table and copy rows across.
                self._conn.execute("ALTER TABLE items RENAME TO items_v1")
                self._conn.execute("DROP INDEX IF EXISTS idx_items_chat")
                for stmt in _statements(TABLES_V2):
                    self._conn.execute(stmt)
                self._conn.execute(
                    "INSERT INTO items (id, chat_id, name, interval_days, last_replaced, last_notified) "
                    "SELECT id, chat_id, name, interval_days, last_replaced, last_notified FROM items_v1"
                )
                # The last-replaced date becomes the first history record.
                self._conn.execute(
                    "INSERT INTO records (item_id, date) SELECT id, last_replaced FROM items_v1"
                )
                self._conn.execute("DROP TABLE items_v1")
            else:
                for stmt in _statements(TABLES_V2):
                    self._conn.execute(stmt)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # --- vehicles -------------------------------------------------------

    def _vehicle_id(self, chat_id: int, name: str) -> int:
        self._conn.execute(
            "INSERT OR IGNORE INTO vehicles (chat_id, name) VALUES (?, ?)", (chat_id, name)
        )
        return self._conn.execute(
            "SELECT id FROM vehicles WHERE chat_id = ? AND name = ?", (chat_id, name)
        ).fetchone()[0]

    def find_vehicle(self, chat_id: int, name: str) -> Vehicle | None:
        return next((v for v in self.list_vehicles(chat_id) if v.name == name), None)

    def list_vehicles(self, chat_id: int) -> list[Vehicle]:
        rows = self._conn.execute(
            "SELECT id, chat_id, name, last_nudged FROM vehicles WHERE chat_id = ? ORDER BY id",
            (chat_id,),
        ).fetchall()
        return [Vehicle(id=r[0], chat_id=r[1], name=r[2], last_nudged=_d(r[3])) for r in rows]

    def all_vehicles(self) -> list[Vehicle]:
        rows = self._conn.execute("SELECT id, chat_id, name, last_nudged FROM vehicles ORDER BY id").fetchall()
        return [Vehicle(id=r[0], chat_id=r[1], name=r[2], last_nudged=_d(r[3])) for r in rows]

    def mark_nudged(self, vehicle_id: int, when: date) -> None:
        with self._tx():
            self._conn.execute("UPDATE vehicles SET last_nudged = ? WHERE id = ?", (when.isoformat(), vehicle_id))

    # --- readings -------------------------------------------------------

    def readings(self, vehicle_id: int) -> list[Reading]:
        rows = self._conn.execute(
            "SELECT date, km FROM readings WHERE vehicle_id = ? ORDER BY date, km, id", (vehicle_id,)
        ).fetchall()
        return [Reading(_d(d), km) for d, km in rows]

    def add_reading(self, vehicle_id: int, when: date, km: int) -> None:
        with self._tx():
            self._insert_reading(vehicle_id, when, km)

    def _insert_reading(self, vehicle_id: int, when: date, km: int) -> None:
        self._conn.execute(
            "INSERT INTO readings (vehicle_id, date, km) VALUES (?, ?, ?)", (vehicle_id, when.isoformat(), km)
        )

    def delete_last_reading(self, vehicle_id: int) -> Reading | None:
        """Undo the most recently entered reading (for typos)."""
        row = self._conn.execute(
            "SELECT id, date, km FROM readings WHERE vehicle_id = ? ORDER BY id DESC LIMIT 1", (vehicle_id,)
        ).fetchone()
        if not row:
            return None
        with self._tx():
            self._conn.execute("DELETE FROM readings WHERE id = ?", (row[0],))
        return Reading(_d(row[1]), row[2])

    # --- items ----------------------------------------------------------

    def get_item(self, item_id: int, chat_id: int) -> Item | None:
        row = self._conn.execute(
            f"SELECT {ITEM_COLS} FROM items WHERE id = ? AND chat_id = ?", (item_id, chat_id)
        ).fetchone()
        return _item(row) if row else None

    def add_item(self, chat_id: int, new: NewItem) -> Item:
        with self._tx():
            vid = self._vehicle_id(chat_id, new.vehicle) if new.vehicle else None
            cur = self._conn.execute(
                "INSERT INTO items (chat_id, name, interval_days, interval_km, last_replaced, "
                "last_km, vehicle_id, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (chat_id, new.name, new.interval_days, new.interval_km,
                 new.last_replaced.isoformat(), new.last_km, vid, new.note),
            )
            item_id = cur.lastrowid
            self._conn.execute(
                "INSERT INTO records (item_id, date, km) VALUES (?, ?, ?)",
                (item_id, new.last_replaced.isoformat(), new.last_km),
            )
            if vid is not None and new.last_km is not None:
                self._insert_reading(vid, new.last_replaced, new.last_km)
        return self.get_item(item_id, chat_id)

    def list_items(self, chat_id: int) -> list[Item]:
        rows = self._conn.execute(
            f"SELECT {ITEM_COLS} FROM items WHERE chat_id = ? ORDER BY id", (chat_id,)
        ).fetchall()
        return [_item(r) for r in rows]

    def all_items(self) -> list[Item]:
        return [_item(r) for r in self._conn.execute(f"SELECT {ITEM_COLS} FROM items ORDER BY id").fetchall()]

    def mark_replaced(self, item_id: int, chat_id: int, when: date) -> Record | None:
        """Start a new cycle and log it. Scoped by chat_id so one chat cannot
        touch another's items. km is unknown until the user replies."""
        with self._tx():
            cur = self._conn.execute(
                "UPDATE items SET last_replaced = ?, last_km = NULL, last_notified = NULL "
                "WHERE id = ? AND chat_id = ?",
                (when.isoformat(), item_id, chat_id),
            )
            if not cur.rowcount:
                return None
            cur = self._conn.execute(
                "INSERT INTO records (item_id, date) VALUES (?, ?)", (item_id, when.isoformat())
            )
        return Record(id=cur.lastrowid, item_id=item_id, date=when, km=None, cost=None, note=None)

    def mark_notified(self, item_id: int, when: date) -> None:
        with self._tx():
            self._conn.execute("UPDATE items SET last_notified = ? WHERE id = ?", (when.isoformat(), item_id))

    def delete_item(self, item_id: int, chat_id: int) -> bool:
        with self._tx():
            cur = self._conn.execute("DELETE FROM items WHERE id = ? AND chat_id = ?", (item_id, chat_id))
        return cur.rowcount > 0

    # --- records --------------------------------------------------------

    def get_record(self, record_id: int, chat_id: int) -> Record | None:
        row = self._conn.execute(
            f"SELECT {RECORD_COLS} FROM records r JOIN items i ON i.id = r.item_id "
            "WHERE r.id = ? AND i.chat_id = ?",
            (record_id, chat_id),
        ).fetchone()
        return _record(row) if row else None

    def update_record(self, record_id: int, chat_id: int, km: int | None,
                      cost: int | None, note: str | None) -> Record | None:
        """Fill in details for a record. A km value also becomes an odometer
        reading and, for the item's latest record, the item's last_km."""
        rec = self.get_record(record_id, chat_id)
        if rec is None:
            return None
        item = self.get_item(rec.item_id, chat_id)
        with self._tx():
            self._conn.execute(
                "UPDATE records SET km = ?, cost = ?, note = ? WHERE id = ?", (km, cost, note, record_id)
            )
            if km is not None and item.vehicle_id is not None:
                self._insert_reading(item.vehicle_id, rec.date, km)
                latest_id = self._conn.execute(
                    "SELECT MAX(id) FROM records WHERE item_id = ?", (item.id,)
                ).fetchone()[0]
                if latest_id == record_id:
                    self._conn.execute("UPDATE items SET last_km = ? WHERE id = ?", (km, item.id))
        return self.get_record(record_id, chat_id)

    def list_records(self, chat_id: int, item_id: int | None = None, limit: int = 10) -> list[tuple[Record, str]]:
        sql = (f"SELECT {RECORD_COLS}, i.name FROM records r JOIN items i ON i.id = r.item_id "
               "WHERE i.chat_id = ?")
        args: list = [chat_id]
        if item_id is not None:
            sql += " AND i.id = ?"
            args.append(item_id)
        sql += " ORDER BY r.date DESC, r.id DESC LIMIT ?"
        args.append(limit)
        return [(_record(r[:6]), r[6]) for r in self._conn.execute(sql, args).fetchall()]

    def count_records(self, item_id: int) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM records WHERE item_id = ?", (item_id,)).fetchone()[0]

    def has_record_on(self, item_id: int, when: date) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM records WHERE item_id = ? AND date = ?", (item_id, when.isoformat())
        ).fetchone() is not None


def _statements(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]


class _Tx:
    """BEGIN/COMMIT, or ROLLBACK on error. Nested use joins the outer one."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._owner = False

    def __enter__(self):
        if not self._conn.in_transaction:
            self._conn.execute("BEGIN")
            self._owner = True
        return self._conn

    def __exit__(self, exc_type, *_):
        if self._owner:
            self._conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False
