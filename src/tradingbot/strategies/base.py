"""Strategy interface.

A strategy is a pure function of a window of closed candles. It keeps no state between
calls, which makes backtest/live parity and restart recovery straightforward.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from functools import cached_property
from typing import ClassVar

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from tradingbot.domain.candle import Candle, SeriesKey
from tradingbot.domain.events import FundingRate
from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.money import round_to_step, to_decimal, to_float
from tradingbot.domain.timeframe import Timeframe

MIN_WARMUP_MULTIPLIER = 5
DEFAULT_WARMUP_MULTIPLIER = 10


@dataclass(frozen=True)
class CandleWindow:
    """The most recent contiguous closed candles, oldest first."""

    series: SeriesKey
    candles: tuple[Candle, ...]
    # Last funding settled strictly before the newest candle closed, if the strategy uses it.
    funding: FundingRate | None = None

    @property
    def last(self) -> Candle:
        return self.candles[-1]

    @cached_property
    def highs(self) -> np.ndarray:
        return np.array([to_float(c.high) for c in self.candles])

    @cached_property
    def lows(self) -> np.ndarray:
        return np.array([to_float(c.low) for c in self.candles])

    @cached_property
    def closes(self) -> np.ndarray:
        return np.array([to_float(c.close) for c in self.candles])


class StrategyParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allow_long: bool = True
    allow_short: bool = True
    reward_multiples: tuple[float, ...] = Field(default=(1.0, 2.0), min_length=1)
    valid_for_bars: int = Field(default=3, ge=1)

    def allows(self, direction: Direction) -> bool:
        return self.allow_long if direction is Direction.LONG else self.allow_short


class Strategy(ABC):
    name: ClassVar[str]
    params_model: ClassVar[type[StrategyParams]]
    uses_funding: ClassVar[bool] = False

    def __init__(
        self, params: StrategyParams, warmup_multiplier: int = DEFAULT_WARMUP_MULTIPLIER
    ) -> None:
        if warmup_multiplier < MIN_WARMUP_MULTIPLIER:
            raise ValueError(f"warm-up multiplier must be at least {MIN_WARMUP_MULTIPLIER}")
        if any(multiple <= 0 for multiple in params.reward_multiples):
            raise ValueError("reward multiples must be positive")
        self.params = params
        self.warmup_multiplier = warmup_multiplier

    @abstractmethod
    def min_bars(self, timeframe: Timeframe) -> int:
        """Fewest candles needed to evaluate at all."""

    @abstractmethod
    def window_bars(self, timeframe: Timeframe) -> int:
        """Fixed window size. Ideas from a shorter window are suppressed."""

    @abstractmethod
    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        """Evaluate the newest closed candle."""


def build_idea(
    *,
    direction: Direction,
    entry: Decimal,
    stop: Decimal,
    params: StrategyParams,
    instrument: Instrument,
    reason: str,
) -> TradeIdea | None:
    """Create an idea on the tick grid, with targets as multiples of the risk.

    Rounding is conservative: the stop moves away from the entry (never understating
    risk) and targets move towards it (never overstating reward).
    """
    if not params.allows(direction):
        return None
    sign = direction.sign
    away_from_entry = ROUND_FLOOR if sign > 0 else ROUND_CEILING
    stop = round_to_step(stop, instrument.tick_size, away_from_entry)
    risk = (entry - stop) * sign
    if stop <= 0 or risk <= 0:
        return None
    targets = tuple(
        round_to_step(
            entry + sign * risk * to_decimal(multiple), instrument.tick_size, away_from_entry
        )
        for multiple in params.reward_multiples
    )
    if any(target <= 0 or (target - entry) * sign <= 0 for target in targets):
        return None
    return TradeIdea(direction, entry, stop, targets, params.valid_for_bars, reason)
