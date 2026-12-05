"""Closed OHLCV candle."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from tradingbot.domain.timeframe import Timeframe


@dataclass(frozen=True, slots=True, order=True)
class SeriesKey:
    """One stream of candles: a symbol on a timeframe."""

    symbol: str
    timeframe: Timeframe

    def __str__(self) -> str:
        return f"{self.symbol} {self.timeframe.value}"


@dataclass(frozen=True, slots=True)
class Candle:
    series: SeriesKey
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def __post_init__(self) -> None:
        if self.series.timeframe.floor(self.open_time) != self.open_time:
            raise ValueError(f"{self.series}: open time {self.open_time} is not aligned")
        if self.low <= 0:
            raise ValueError(f"{self.series}: prices must be positive")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError(f"{self.series}: inconsistent OHLC at {self.open_time}")
        if self.volume < 0:
            raise ValueError(f"{self.series}: negative volume at {self.open_time}")

    @property
    def close_time(self) -> datetime:
        return self.open_time + self.series.timeframe.duration
