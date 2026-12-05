"""Events flowing from a data adapter into the engine.

Every event carries its own timestamps, so the engine never reads the system clock and a
recorded session can be replayed exactly.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from tradingbot.domain.candle import Candle, SeriesKey


class CandleKind(StrEnum):
    HISTORY = "history"  # preload used for warm-up only; never evaluated
    LIVE = "live"  # delivered in normal operation
    BACKFILL = "backfill"  # recovered after it was missed


@dataclass(frozen=True, slots=True)
class CandleEvent:
    candle: Candle
    received_at: datetime
    kind: CandleKind = CandleKind.LIVE

    @property
    def series(self) -> SeriesKey:
        return self.candle.series


@dataclass(frozen=True, slots=True)
class GapDetected:
    series: SeriesKey
    missing_from: datetime
    missing_to: datetime  # open time of the last missed candle
    at: datetime


@dataclass(frozen=True, slots=True)
class GapResolved:
    series: SeriesKey
    at: datetime
    filled: bool


@dataclass(frozen=True, slots=True)
class FeedStale:
    series: SeriesKey
    at: datetime
    expected_open: datetime


@dataclass(frozen=True, slots=True)
class FeedRecovered:
    series: SeriesKey
    at: datetime


@dataclass(frozen=True, slots=True)
class SourceError:
    series: SeriesKey
    at: datetime
    message: str


MarketEvent = CandleEvent | GapDetected | GapResolved | FeedStale | FeedRecovered | SourceError
