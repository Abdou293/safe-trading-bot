"""EDUCATIONAL EXAMPLE: RSI mean reversion. Not designed to be profitable."""

from pydantic import Field, model_validator

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.atr_exits import AtrExitParams, atr_idea
from tradingbot.strategies.base import CandleWindow, Strategy
from tradingbot.strategies.indicators import rsi


class RsiMeanReversionParams(AtrExitParams):
    period: int = Field(default=14, ge=2)
    oversold: float = Field(default=30.0, gt=0, lt=100)
    overbought: float = Field(default=70.0, gt=0, lt=100)

    @model_validator(mode="after")
    def _check_levels(self) -> "RsiMeanReversionParams":
        if self.oversold >= self.overbought:
            raise ValueError("oversold level must be below overbought level")
        return self


class RsiMeanReversion(Strategy):
    name = "rsi_mean_reversion"
    params_model = RsiMeanReversionParams
    params: RsiMeanReversionParams

    def min_bars(self, timeframe: Timeframe) -> int:
        return max(self.params.period + 2, self.params.atr_period + 1)

    def window_bars(self, timeframe: Timeframe) -> int:
        longest = max(self.params.period, self.params.atr_period)
        return max(longest * self.warmup_multiplier, self.min_bars(timeframe))

    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        values = rsi(window.closes, self.params.period)
        previous, current = values[-2], values[-1]
        if previous <= self.params.oversold < current:
            direction, reason = Direction.LONG, "RSI recovered from oversold"
        elif previous >= self.params.overbought > current:
            direction, reason = Direction.SHORT, "RSI fell back from overbought"
        else:
            return None
        return atr_idea(window, instrument, direction, self.params, reason)
