"""Shared test helpers. All tests run offline."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import CandleEvent, CandleKind
from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.base import CandleWindow, Strategy, StrategyParams

SYMBOL = "BTC/USDT:USDT"
SERIES = SeriesKey(SYMBOL, Timeframe.M5)
START = datetime(2026, 3, 2, tzinfo=UTC)
INSTRUMENT = Instrument(SYMBOL, Decimal("0.1"), Decimal("0.001"), Decimal("0.001"), Decimal(100))


def candle(index, close=100, *, series=SERIES, start=START, high=None, low=None, open_=None):
    close = Decimal(str(close))
    open_ = close if open_ is None else Decimal(str(open_))
    high = max(open_, close) + 1 if high is None else Decimal(str(high))
    low = min(open_, close) - 1 if low is None else Decimal(str(low))
    open_time = start + series.timeframe.duration * index
    return Candle(series, open_time, open_, high, low, close, Decimal(10))


def event(index, close=100, *, kind=CandleKind.LIVE, delay=0, **kwargs):
    item = candle(index, close, **kwargs)
    return CandleEvent(item, item.close_time + timedelta(seconds=delay), kind)


def collect(stream):
    async def gather():
        return [item async for item in stream]

    return asyncio.run(gather())


class AlwaysLong(Strategy):
    """Test double: proposes a trade on every candle it is asked about."""

    name = "always_long"
    params_model = StrategyParams

    def __init__(self, minimum=2, window=4):
        super().__init__(StrategyParams())
        self.minimum, self.window = minimum, window
        self.seen: list[CandleWindow] = []

    def min_bars(self, timeframe):
        return self.minimum

    def window_bars(self, timeframe):
        return self.window

    def on_candle(self, window, instrument):
        self.seen.append(window)
        entry = window.last.close
        return TradeIdea(Direction.LONG, entry, entry - 1, (entry + 1,), 3, "test")


@pytest.fixture
def instrument():
    return INSTRUMENT
