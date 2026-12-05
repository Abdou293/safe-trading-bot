"""SYNTHETIC data for demos and tests: a seeded random walk, not market data."""

import random
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from tradingbot.data.ordering import chronological
from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import CandleEvent, MarketEvent
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import price_from_float, to_float


def generate_candles(
    series: SeriesKey,
    instrument: Instrument,
    start: datetime,
    count: int,
    *,
    seed: int = 7,
    start_price: Decimal = Decimal(100),
    volatility: float = 0.002,
) -> list[Candle]:
    rng = random.Random(f"{seed}:{series}")
    tick = instrument.tick_size
    close = start_price
    candles = []
    for index in range(count):
        open_ = close
        moved = to_float(open_) * (1 + rng.gauss(0, volatility))
        close = max(price_from_float(moved, tick), tick * 10)
        wick_up = abs(rng.gauss(0, volatility / 2))
        wick_down = abs(rng.gauss(0, volatility / 2))
        high = max(
            price_from_float(to_float(max(open_, close)) * (1 + wick_up), tick), open_, close
        )
        low = min(
            price_from_float(to_float(min(open_, close)) * (1 - wick_down), tick), open_, close
        )
        volume = Decimal(rng.randint(1, 1000))
        open_time = start + series.timeframe.duration * index
        candles.append(Candle(series, open_time, open_, high, max(low, tick), close, volume))
    return candles


@dataclass(frozen=True)
class Faults:
    """Problems injected into the stream, by candle index within each series."""

    drop: frozenset[int] = frozenset()
    duplicate: frozenset[int] = frozenset()
    delay: Mapping[int, timedelta] = field(default_factory=dict)


class SimulatedAdapter:
    def __init__(
        self, candles: Mapping[SeriesKey, Sequence[Candle]], faults: Faults | None = None
    ) -> None:
        self._candles = {key: list(value) for key, value in candles.items()}
        self._faults = faults or Faults()

    async def stream(self, series: Sequence[SeriesKey]) -> AsyncIterator[MarketEvent]:
        index_of = {
            (key, candle.open_time): index
            for key in series
            for index, candle in enumerate(self._candles[key])
        }
        for candle in chronological(c for key in series for c in self._candles[key]):
            index = index_of[candle.series, candle.open_time]
            if index in self._faults.drop:
                continue
            received_at = candle.close_time + self._faults.delay.get(index, timedelta(0))
            yield CandleEvent(candle, received_at)
            if index in self._faults.duplicate:
                yield CandleEvent(candle, received_at)
