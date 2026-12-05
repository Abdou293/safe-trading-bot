"""Strategies available to the configuration file."""

from collections.abc import Mapping
from typing import Any

from tradingbot.strategies.base import DEFAULT_WARMUP_MULTIPLIER, Strategy
from tradingbot.strategies.donchian_breakout import DonchianBreakout
from tradingbot.strategies.funding_extreme import FundingExtreme
from tradingbot.strategies.opening_range_breakout import OpeningRangeBreakout
from tradingbot.strategies.rsi_mean_reversion import RsiMeanReversion
from tradingbot.strategies.sma_crossover import SmaCrossover
from tradingbot.strategies.trend_pullback import TrendPullback

STRATEGIES: dict[str, type[Strategy]] = {
    cls.name: cls
    for cls in (
        SmaCrossover,
        RsiMeanReversion,
        OpeningRangeBreakout,
        DonchianBreakout,
        TrendPullback,
        FundingExtreme,
    )
}


def create_strategy(
    name: str,
    params: Mapping[str, Any] | None = None,
    warmup_multiplier: int = DEFAULT_WARMUP_MULTIPLIER,
) -> Strategy:
    try:
        cls = STRATEGIES[name]
    except KeyError:
        raise ValueError(f"unknown strategy {name!r}; known: {sorted(STRATEGIES)}") from None
    return cls(cls.params_model.model_validate(dict(params or {})), warmup_multiplier)
