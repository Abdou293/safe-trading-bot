"""Application and error log, with bot tokens removed from every line."""

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

TOKEN = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class RedactingFormatter(logging.Formatter):
    """Redacts the finished text, so tracebacks are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return TOKEN.sub("<token>", super().format(record))


def setup_logging(path: Path = Path("logs/tradingbot.log")) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    formatter = RedactingFormatter(FORMAT)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"),
        logging.StreamHandler(),
    ]
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)
    # These log every request URL, and Telegram URLs contain the token.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
