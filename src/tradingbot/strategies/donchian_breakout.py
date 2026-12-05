"""EDUCATIONAL EXAMPLE: Donchian channel breakout. Not claimed to be profitable."""

from pydantic import Field

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.atr_exits import AtrExitParams, atr_idea
from tradingbot.strategies.base import CandleWindow, Strategy


class DonchianBreakoutParams(AtrExitParams):
    channel_period: int = Field(default=20, ge=2)
    reward_multiples: tuple[float, ...] = Field(default=(2.0, 4.0), min_length=1)


class DonchianBreakout(Strategy):
    name = "donchian_breakout"
    params_model = DonchianBreakoutParams
    params: DonchianBreakoutParams

    def min_bars(self, timeframe: Timeframe) -> int:
        # Two channels are compared: the current one and the one a candle earlier.
        return max(self.params.channel_period + 2, self.params.atr_period + 1)

    def window_bars(self, timeframe: Timeframe) -> int:
        # Only the ATR is recursive; the channel needs no extra warm-up.
        return max(self.params.atr_period * self.warmup_multiplier, self.min_bars(timeframe))

    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        period = self.params.channel_period
        previous, current = window.closes[-2], window.closes[-1]
        highs, lows = window.highs, window.lows
        if current > highs[-period - 1 : -1].max() and previous <= highs[-period - 2 : -2].max():
            direction, reason = Direction.LONG, f"closed above the {period}-candle high"
        elif current < lows[-period - 1 : -1].min() and previous >= lows[-period - 2 : -2].min():
            direction, reason = Direction.SHORT, f"closed below the {period}-candle low"
        else:
            return None
        return atr_idea(window, instrument, direction, self.params, reason)
