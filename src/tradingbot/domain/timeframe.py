"""Candle timeframes and UTC time alignment."""

from datetime import UTC, datetime, timedelta
from enum import StrEnum

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_MINUTES = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h": 120,
    "4h": 240,
    "1d": 1440,
}


class Timeframe(StrEnum):
    M1 = "1m"
    M3 = "3m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H2 = "2h"
    H4 = "4h"
    D1 = "1d"

    @property
    def minutes(self) -> int:
        return _MINUTES[self.value]

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.minutes)

    def floor(self, moment: datetime) -> datetime:
        """Open time of the candle that contains ``moment``."""
        require_utc(moment)
        return moment - (moment - EPOCH) % self.duration


def require_utc(moment: datetime) -> None:
    """Reject naive or non-UTC datetimes."""
    if moment.utcoffset() != timedelta(0):
        raise ValueError(f"expected a UTC datetime, got {moment!r}")
