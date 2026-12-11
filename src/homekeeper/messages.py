"""User-facing text and parsing of chat input (pure, testable)."""

import re
from collections.abc import Sequence
from datetime import date

from homekeeper.core import (
    MAX_NOTE_LEN,
    MAX_ODOMETER_KM,
    Item,
    Reading,
    Record,
    effective_due,
    estimate_km,
    km_target,
    parse_int,
)

ACTIONS = ("done", "del", "delok", "cancel")
MAX_COST = 10_000_000
_MARKER = re.compile(r"紀錄 #(\d+)")


def _title(item: Item, vehicle_name: str | None) -> str:
    return f"{item.name}（{vehicle_name}）" if vehicle_name else item.name


def _days_part(due: date | None, today: date) -> str:
    if due is None:
        return "到期日待估計（需要兩次以上、間隔 7 天的里程回報）"
    delta = (due - today).days
    if delta > 0:
        return f"還有 {delta} 天（{due.isoformat()}）"
    if delta == 0:
        return "今天到期"
    return f"已逾期 {-delta} 天（{due.isoformat()}）"


def _km_part(item: Item, readings: Sequence[Reading], today: date) -> str | None:
    if item.interval_km is None:
        return None
    target = km_target(item, list(readings))
    est = estimate_km(list(readings), today)
    if target is None or est is None:
        return "尚未記錄里程"
    km, is_estimate = est
    remaining = target - km
    prefix = "約" if is_estimate else ""
    if remaining > 0:
        return f"{prefix}還差 {remaining:,} 公里"
    return f"{prefix}已超過 {-remaining:,} 公里"


def format_status(item: Item, today: date, readings: Sequence[Reading] = (),
                  vehicle_name: str | None = None) -> str:
    text = f"{_title(item, vehicle_name)}：{_days_part(effective_due(item, list(readings)), today)}"
    km = _km_part(item, readings, today)
    return f"{text}，{km}" if km else text


def reminder_text(item: Item, today: date, readings: Sequence[Reading] = (),
                  vehicle_name: str | None = None) -> str:
    text = f"該更換了！\n{format_status(item, today, readings, vehicle_name)}"
    if item.note:
        text += f"\n備註：{item.note}"
    return text + "\n換好後請按下方按鈕。"


def nudge_text(vehicle_name: str) -> str:
    return (f"已經 30 天沒有回報「{vehicle_name}」的里程了，里程保養的預估會越來越不準。\n"
            f"請輸入：/km {vehicle_name} 目前里程")


def parse_callback(data: str | None) -> tuple[str, int] | None:
    """Parse 'action:id'. Callback data comes from the client, so validate it."""
    if not data:
        return None
    parts = data.split(":")
    if len(parts) != 2 or parts[0] not in ACTIONS or not parts[1].isdigit():
        return None
    return parts[0], int(parts[1])


# --- record details reply ------------------------------------------------


def record_prompt(record_id: int, item_name: str, with_km: bool) -> str:
    # The record id travels inside the prompt text, so the reply can be
    # matched to its record even after the bot restarts.
    fields = "里程 金額 備註" if with_km else "金額 備註"
    example = "45230 1800 原廠機油" if with_km else "650 三道濾芯組"
    return (f"已記錄「{item_name}」更換（紀錄 #{record_id}）。\n"
            f"要補充細節請「回覆」這則訊息：{fields}\n"
            f"例如：{example}　不填的欄位用 - 代替，不需要就忽略。")


def parse_record_marker(text: str | None) -> int | None:
    m = _MARKER.search(text or "")
    return int(m.group(1)) if m else None


def parse_record_reply(text: str, with_km: bool) -> tuple[int | None, int | None, str | None]:
    tokens = (text or "").split()
    if not tokens:
        raise ValueError("請輸入內容")

    def num(token: str, field: str, hi: int) -> int | None:
        return None if token == "-" else parse_int(token, field, 0, hi)

    km = None
    if with_km:
        km = num(tokens.pop(0), "里程", MAX_ODOMETER_KM)
    cost = num(tokens.pop(0), "金額", MAX_COST) if tokens else None
    note = " ".join(tokens) or None
    if note == "-":
        note = None
    if note and len(note) > MAX_NOTE_LEN:
        raise ValueError(f"備註最多 {MAX_NOTE_LEN} 字")
    return km, cost, note


# --- /km -------------------------------------------------------------------


def _resolve_vehicle(name: str | None, names: Sequence[str]) -> str:
    if not names:
        raise ValueError("還沒有任何車輛，請先用表單新增一個有填車輛的項目")
    if name is None:
        if len(names) == 1:
            return names[0]
        raise ValueError(f"請指定車輛：{'、'.join(names)}")
    if name not in names:
        raise ValueError(f"找不到車輛「{name}」，目前有：{'、'.join(names)}")
    return name


def parse_km_args(args: Sequence[str], names: Sequence[str]):
    """'/km [車輛] 里程' -> ('set', name, km); '/km undo [車輛]' -> ('undo', name)."""
    args = list(args)
    if args and args[0].lower() == "undo":
        if len(args) > 2:
            raise ValueError("用法：/km undo [車輛]")
        return "undo", _resolve_vehicle(args[1] if len(args) == 2 else None, names)
    if len(args) == 1:
        name, raw = None, args[0]
    elif len(args) == 2:
        name, raw = args
    else:
        raise ValueError("用法：/km [車輛] 目前里程，例如 /km 車子 45230")
    vehicle = _resolve_vehicle(name, names)
    return "set", vehicle, parse_int(raw, "里程", 0, MAX_ODOMETER_KM)


# --- /history --------------------------------------------------------------


def format_history(rows: Sequence[tuple[Record, str]]) -> str:
    lines = []
    for rec, name in rows:
        parts = [f"{rec.date.isoformat()} {name}"]
        if rec.km is not None:
            parts.append(f"{rec.km:,} km")
        if rec.cost is not None:
            parts.append(f"${rec.cost:,}")
        if rec.note:
            parts.append(rec.note)
        lines.append("｜".join(parts))
    return "\n".join(lines)
