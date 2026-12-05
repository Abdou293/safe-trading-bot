"""Performance metrics. Statistics are floats; money stays in the trades."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import numpy as np

from tradingbot.backtest.simulator import SimulationResult, Trade
from tradingbot.domain.money import to_float

DAYS_PER_YEAR = 365  # crypto trades every day


@dataclass(frozen=True)
class Metrics:
    trades: int
    total_return_pct: float
    max_drawdown_pct: float
    win_rate_pct: float | None
    profit_factor: float | None  # None when there are no losing trades or no trades
    average_r: float | None
    exposure_pct: float
    sharpe: float | None  # daily marked-to-market returns, annualised, zero risk-free rate
    net_pnl: Decimal
    fees: Decimal
    funding: Decimal


def sharpe_ratio(initial: Decimal, daily: Sequence[tuple[date, Decimal]]) -> float | None:
    equity = np.array([to_float(initial), *(to_float(value) for _, value in daily)])
    if len(equity) < 3 or np.any(equity[:-1] <= 0):
        return None
    returns = np.diff(equity) / equity[:-1]
    spread = returns.std(ddof=1)
    if spread == 0:
        return None
    return float(returns.mean() / spread * math.sqrt(DAYS_PER_YEAR))


def summarise(
    trades: Sequence[Trade],
    initial: Decimal,
    final: Decimal,
    daily: Sequence[tuple[date, Decimal]],
    max_drawdown: float,
    bars_in_market: int,
    bars_total: int,
) -> Metrics:
    wins = sum((t.net_pnl for t in trades if t.net_pnl > 0), Decimal(0))
    losses = -sum((t.net_pnl for t in trades if t.net_pnl <= 0), Decimal(0))
    count = len(trades)
    return Metrics(
        trades=count,
        total_return_pct=to_float((final - initial) / initial) * 100,
        max_drawdown_pct=max_drawdown * 100,
        win_rate_pct=100 * sum(t.net_pnl > 0 for t in trades) / count if count else None,
        profit_factor=to_float(wins / losses) if losses > 0 else None,
        average_r=sum(t.r_multiple for t in trades) / count if count else None,
        exposure_pct=100 * bars_in_market / bars_total if bars_total else 0.0,
        sharpe=sharpe_ratio(initial, daily),
        net_pnl=final - initial,
        fees=sum((t.fees for t in trades), Decimal(0)),
        funding=sum((t.funding for t in trades), Decimal(0)),
    )


def metrics_of(result: SimulationResult) -> Metrics:
    return summarise(
        result.trades,
        result.initial_balance,
        result.final_equity,
        result.daily_equity,
        result.max_drawdown,
        result.bars_in_market,
        result.bars_total,
    )
