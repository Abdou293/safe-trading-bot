"""EDUCATIONAL EXAMPLE: simple moving average crossover. Not designed to be profitable."""

from pydantic import Field, model_validator

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.atr_exits import AtrExitParams, atr_idea
from tradingbot.strategies.base import CandleWindow, Strategy
from tradingbot.strategies.indicators import sma


class SmaCrossoverParams(AtrExitParams):
    fast: int = Field(default=20, ge=2)
    slow: int = Field(default=50, ge=3)

    @model_validator(mode="after")
    def _check_order(self) -> "SmaCrossoverParams":
        if self.fast >= self.slow:
            raise ValueError("fast period must be shorter than slow period")
        return self


class SmaCrossover(Strategy):
    name = "sma_crossover"
    params_model = SmaCrossoverParams
    params: SmaCrossoverParams

    def min_bars(self, timeframe: Timeframe) -> int:
        return max(self.params.slow, self.params.atr_period) + 1

    def window_bars(self, timeframe: Timeframe) -> int:
        longest = max(self.params.slow, self.params.atr_period)
        return max(longest * self.warmup_multiplier, self.min_bars(timeframe))

    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        spread = sma(window.closes, self.params.fast) - sma(window.closes, self.params.slow)
        previous, current = spread[-2], spread[-1]
        if previous <= 0 < current:
            direction, reason = Direction.LONG, "fast SMA crossed above slow SMA"
        elif previous >= 0 > current:
            direction, reason = Direction.SHORT, "fast SMA crossed below slow SMA"
        else:
            return None
        return atr_idea(window, instrument, direction, self.params, reason)
