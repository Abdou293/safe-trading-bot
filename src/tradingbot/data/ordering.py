"""Deterministic ordering of candles from several series."""

from collections.abc import Iterable
from datetime import datetime, timedelta

from tradingbot.domain.candle import Candle


def chronological_key(candle: Candle) -> tuple[datetime, timedelta, str]:
    """Order by close time, then shorter timeframe first, then symbol."""
    return candle.close_time, candle.series.timeframe.duration, candle.series.symbol


def chronological(candles: Iterable[Candle]) -> list[Candle]:
    return sorted(candles, key=chronological_key)
