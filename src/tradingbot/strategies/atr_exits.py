"""Shared ATR-based stop placement for indicator strategies."""

from pydantic import Field

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import price_from_float
from tradingbot.strategies.base import CandleWindow, StrategyParams, build_idea
from tradingbot.strategies.indicators import atr


class AtrExitParams(StrategyParams):
    atr_period: int = Field(default=14, ge=2)
    atr_stop_multiple: float = Field(default=2.0, gt=0)


def atr_idea(
    window: CandleWindow,
    instrument: Instrument,
    direction: Direction,
    params: AtrExitParams,
    reason: str,
) -> TradeIdea | None:
    average_range = atr(window.highs, window.lows, window.closes, params.atr_period)[-1]
    distance = price_from_float(average_range * params.atr_stop_multiple, instrument.tick_size)
    entry = window.last.close
    return build_idea(
        direction=direction,
        entry=entry,
        stop=entry - direction.sign * distance,
        params=params,
        instrument=instrument,
        reason=reason,
    )
