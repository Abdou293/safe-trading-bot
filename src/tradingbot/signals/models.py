"""A signal as sent to the user, and its life as seen in the market data."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.ideas import Direction


class SignalStatus(StrEnum):
    PENDING = "pending"  # waiting for the first candle an entry could use
    OPEN = "open"  # the market allowed an entry; stop and targets are watched
    CLOSED = "closed"  # stop or last target reached
    EXPIRED = "expired"  # no valid entry


ACTIVE = (SignalStatus.PENDING, SignalStatus.OPEN)


def signal_id(
    exchange: str, strategy: str, series: SeriesKey, close_time: datetime, direction: Direction
) -> str:
    """Equal inputs give equal IDs.

    Strategy parameters are deliberately left out: changing a setting and restarting must
    not produce a second signal for the same candle.
    """
    text = "|".join(
        (
            exchange,
            strategy,
            series.symbol,
            series.timeframe.value,
            close_time.isoformat(),
            direction.value,
        )
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Signal:
    id: str
    exchange: str
    strategy: str
    series: SeriesKey
    candle_close_time: datetime
    direction: Direction
    entry: Decimal  # reference entry: close of the signal candle
    stop: Decimal
    targets: tuple[Decimal, ...]
    valid_until: datetime
    tick_size: Decimal
    reason: str
    checked_until: datetime  # market data up to here has been applied
    status: SignalStatus = SignalStatus.PENDING
    targets_hit: int = 0
    outcome: str | None = None  # stop | targets | price-past-stop | price-past-target | no-data
    closed_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.status in ACTIVE
