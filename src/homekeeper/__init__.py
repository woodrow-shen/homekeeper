import logging
import os
import sys


def main() -> None:
    from homekeeper.bot import build_app
    from homekeeper.config import load_config

    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    # httpx logs every polling request (with the bot token in the URL) at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        cfg = load_config(os.environ)
    except ValueError as e:
        sys.exit(f"config error: {e}")
    build_app(cfg).run_polling()
