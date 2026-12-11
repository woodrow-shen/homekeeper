"""Configuration from environment variables, validated at startup."""

from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Config:
    token: str
    allowed_chat_ids: frozenset[int]
    webapp_url: str
    db_path: str
    timezone: str
    remind_hour: int


def load_config(env: Mapping[str, str]) -> Config:
    token = env.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required")

    # Allowlist: the bot is personal, so strangers who find it get nothing.
    raw_ids = [s.strip() for s in env.get("ALLOWED_CHAT_IDS", "").split(",") if s.strip()]
    if not raw_ids:
        raise ValueError("ALLOWED_CHAT_IDS is required (comma-separated chat ids)")
    try:
        allowed = frozenset(int(s) for s in raw_ids)
    except ValueError as e:
        raise ValueError("ALLOWED_CHAT_IDS must be integers") from e

    # Telegram only opens Mini Apps over HTTPS.
    webapp_url = env.get("WEBAPP_URL", "").strip()
    if not webapp_url.startswith("https://"):
        raise ValueError("WEBAPP_URL must be an https:// URL")

    tz = env.get("TZ_NAME", "Asia/Taipei").strip()
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError(f"Unknown TZ_NAME: {tz}") from e

    try:
        hour = int(env.get("REMIND_HOUR", "9"))
    except ValueError as e:
        raise ValueError("REMIND_HOUR must be an integer") from e
    if not 0 <= hour <= 23:
        raise ValueError("REMIND_HOUR must be 0-23")

    return Config(
        token=token,
        allowed_chat_ids=allowed,
        webapp_url=webapp_url,
        db_path=env.get("DB_PATH", "homekeeper.db").strip(),
        timezone=tz,
        remind_hour=hour,
    )
