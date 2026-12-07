"""Is the system receiving data and delivering messages?

Judged only from what is stored, so the dashboard and the health endpoint can ask while the
signal process runs, or after it stopped.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from tradingbot.app.accounts import KILLED, PAUSED
from tradingbot.app.config import AppConfig
from tradingbot.app.service import TRACKING
from tradingbot.domain.candle import SeriesKey
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import MessageStatus

GRACE = timedelta(seconds=60)


@dataclass(frozen=True)
class SeriesHealth:
    symbol: str
    timeframe: str
    last_close: datetime | None
    stale: bool


@dataclass(frozen=True)
class Health:
    status: str  # ok | stale | no-data
    paused: bool
    killed: bool
    series: tuple[SeriesHealth, ...]
    pending: int
    uncertain: int
    failed: int


def watched(config: AppConfig) -> list[SeriesKey]:
    """The series the signal process follows for this configuration."""
    keys = {SeriesKey(entry.symbol, entry.timeframe) for entry in config.strategies}
    keys |= {SeriesKey(key.symbol, TRACKING) for key in keys}
    return sorted(keys)


def check(store: Store, config: AppConfig, now: datetime) -> Health:
    with store.transaction() as tx:
        cursors = tx.cursors()
        paused, killed = tx.flag(PAUSED), tx.flag(KILLED)
        waiting = [m.status for m in tx.messages()]
    series = []
    for key in watched(config):
        last = cursors.get(key)
        # One candle may still be forming; a second missing one is a problem.
        stale = last is None or now - last > key.timeframe.duration * 2 + GRACE
        series.append(SeriesHealth(key.symbol, key.timeframe.value, last, stale))
    if all(item.last_close is None for item in series):
        status = "no-data"
    else:
        status = "stale" if any(item.stale for item in series) else "ok"
    return Health(
        status,
        paused,
        killed,
        tuple(series),
        waiting.count(MessageStatus.PENDING),
        waiting.count(MessageStatus.UNCERTAIN),
        waiting.count(MessageStatus.FAILED),
    )
