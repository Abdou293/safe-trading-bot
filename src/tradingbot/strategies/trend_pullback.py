"""EDUCATIONAL EXAMPLE: pullback entry in a long-term trend. Not claimed to be profitable."""

from pydantic import Field, model_validator

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.atr_exits import AtrExitParams, atr_idea
from tradingbot.strategies.base import CandleWindow, Strategy
from tradingbot.strategies.indicators import ema


class TrendPullbackParams(AtrExitParams):
    pullback_period: int = Field(default=20, ge=2)
    trend_period: int = Field(default=180, ge=3)  # about 30 days of 4h candles
    reward_multiples: tuple[float, ...] = Field(default=(2.0, 4.0), min_length=1)

    @model_validator(mode="after")
    def _check_order(self) -> "TrendPullbackParams":
        if self.pullback_period >= self.trend_period:
            raise ValueError("pullback period must be shorter than trend period")
        return self


class TrendPullback(Strategy):
    name = "trend_pullback"
    params_model = TrendPullbackParams
    params: TrendPullbackParams

    def min_bars(self, timeframe: Timeframe) -> int:
        return max(self.params.trend_period, self.params.atr_period) + 1

    def window_bars(self, timeframe: Timeframe) -> int:
        longest = max(self.params.trend_period, self.params.atr_period)
        return max(longest * self.warmup_multiplier, self.min_bars(timeframe))

    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        closes = window.closes
        short = ema(closes, self.params.pullback_period)
        trend = ema(closes, self.params.trend_period)[-1]
        previous, current = closes[-2], closes[-1]
        if current > trend and previous <= short[-2] and current > short[-1]:
            direction, reason = Direction.LONG, "pullback ended in an uptrend"
        elif current < trend and previous >= short[-2] and current < short[-1]:
            direction, reason = Direction.SHORT, "pullback ended in a downtrend"
        else:
            return None
        return atr_idea(window, instrument, direction, self.params, reason)
