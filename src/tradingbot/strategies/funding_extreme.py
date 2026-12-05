"""EDUCATIONAL EXAMPLE: fade a crowded funding rate. Not claimed to be profitable."""

from datetime import timedelta
from decimal import Decimal

from pydantic import Field

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.atr_exits import AtrExitParams, atr_idea
from tradingbot.strategies.base import CandleWindow, Strategy


class FundingExtremeParams(AtrExitParams):
    threshold: Decimal = Field(default=Decimal("0.0005"), gt=0)
    max_funding_age_hours: int = Field(default=16, ge=1)  # older funding is not trusted
    reward_multiples: tuple[float, ...] = Field(default=(2.0, 4.0), min_length=1)


class FundingExtreme(Strategy):
    name = "funding_extreme"
    params_model = FundingExtremeParams
    params: FundingExtremeParams
    uses_funding = True

    def min_bars(self, timeframe: Timeframe) -> int:
        return self.params.atr_period + 1

    def window_bars(self, timeframe: Timeframe) -> int:
        return max(self.params.atr_period * self.warmup_multiplier, self.min_bars(timeframe))

    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        funding, candle = window.funding, window.last
        max_age = timedelta(hours=self.params.max_funding_age_hours)
        if funding is None or candle.close_time - funding.settled_at > max_age:
            return None
        if funding.rate >= self.params.threshold and candle.close < candle.open:
            direction, reason = Direction.SHORT, "longs are crowded and price turned down"
        elif funding.rate <= -self.params.threshold and candle.close > candle.open:
            direction, reason = Direction.LONG, "shorts are crowded and price turned up"
        else:
            return None
        return atr_idea(window, instrument, direction, self.params, reason)
