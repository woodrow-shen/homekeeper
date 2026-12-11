import pytest

from homekeeper.config import load_config

BASE = {
    "TELEGRAM_BOT_TOKEN": "123:abc",
    "ALLOWED_CHAT_IDS": "100, 200",
    "WEBAPP_URL": "https://example.github.io/homekeeper/",
}


def test_defaults():
    cfg = load_config(BASE)
    assert cfg.token == "123:abc"
    assert cfg.allowed_chat_ids == frozenset({100, 200})
    assert cfg.webapp_url == "https://example.github.io/homekeeper/"
    assert cfg.db_path == "homekeeper.db"
    assert cfg.timezone == "Asia/Taipei"
    assert cfg.remind_hour == 9


def test_overrides():
    cfg = load_config({**BASE, "DB_PATH": "/data/x.db", "TZ_NAME": "UTC", "REMIND_HOUR": "20"})
    assert (cfg.db_path, cfg.timezone, cfg.remind_hour) == ("/data/x.db", "UTC", 20)


@pytest.mark.parametrize(
    "override",
    [
        {"TELEGRAM_BOT_TOKEN": ""},
        {"ALLOWED_CHAT_IDS": ""},
        {"ALLOWED_CHAT_IDS": "abc"},
        {"WEBAPP_URL": "http://insecure.example/"},
        {"TZ_NAME": "Not/AZone"},
        {"REMIND_HOUR": "24"},
    ],
)
def test_invalid_config_raises(override):
    with pytest.raises(ValueError):
        load_config({**BASE, **override})
