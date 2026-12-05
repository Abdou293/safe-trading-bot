"""Walk-forward testing: choose parameters on one period, judge them on the next.

Signals for every parameter set can be generated once over the whole history because the
engine is causal: a signal depends only on candles that closed before it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from tradingbot.backtest.funding import FundingSchedule
from tradingbot.backtest.metrics import Metrics, metrics_of, summarise
from tradingbot.backtest.simulator import SimulationSettings, simulate
from tradingbot.domain.candle import Candle
from tradingbot.domain.instrument import Instrument
from tradingbot.engine.outputs import SignalCandidate


@dataclass(frozen=True)
class ParameterSet:
    params: dict[str, Any]
    signals: Sequence[SignalCandidate]


@dataclass(frozen=True)
class Fold:
    train_start: datetime
    train_end: datetime  # also the start of the test period
    test_end: datetime


@dataclass(frozen=True)
class FoldResult:
    fold: Fold
    params: dict[str, Any]
    selected: bool  # False: no set had enough trades, so the default was used
    train: Metrics
    test: Metrics


@dataclass(frozen=True)
class WalkForwardResult:
    folds: tuple[FoldResult, ...]
    out_of_sample: Metrics
    daily_equity: tuple
    in_sample_average_r: float | None
    sets_tried: int
    warnings: tuple[str, ...]


def add_months(moment: datetime, months: int) -> datetime:
    total = moment.year * 12 + moment.month - 1 + months
    return moment.replace(year=total // 12, month=total % 12 + 1)


def make_folds(
    start: datetime, end: datetime, train_months: int = 6, test_months: int = 2
) -> list[Fold]:
    if start.day != 1:
        raise ValueError("walk-forward periods must start on the first day of a month")
    folds = []
    offset = 0
    while True:
        train_start = add_months(start, offset)
        train_end = add_months(train_start, train_months)
        test_end = add_months(train_end, test_months)
        if test_end > end:
            return folds
        folds.append(Fold(train_start, train_end, test_end))
        offset += test_months


def overfitting_warnings(
    in_sample: float | None, out_of_sample: float | None, trades: int, min_trades: int
) -> list[str]:
    warnings = []
    if trades < min_trades:
        warnings.append(
            f"INSUFFICIENT SAMPLE: only {trades} out-of-sample trades (minimum {min_trades})."
        )
    if in_sample is None or out_of_sample is None:
        return warnings
    if in_sample > 0 and out_of_sample <= 0:
        warnings.append("OVERFITTING WARNING: profitable in sample, losing out of sample.")
    elif in_sample > 0 and out_of_sample < in_sample / 2:
        warnings.append(
            "OVERFITTING WARNING: out-of-sample average R is less than half of in-sample."
        )
    elif out_of_sample <= 0:
        warnings.append("NO EDGE FOUND: losing both in sample and out of sample.")
    return warnings


def walk_forward(
    sets: Sequence[ParameterSet],
    default: int,
    candles: Sequence[Candle],
    instrument: Instrument,
    settings: SimulationSettings,
    folds: Sequence[Fold],
    *,
    funding: FundingSchedule | None = None,
    min_trades: int = 30,
) -> WalkForwardResult:
    if not folds:
        raise ValueError("the period is too short for a single walk-forward fold")
    opens = [c.open_time for c in candles]
    results: list[FoldResult] = []
    trades, daily = [], []
    balance = peak = settings.initial_balance
    drawdown = 0.0
    in_market = total = 0
    train_r_sum, train_trades = 0.0, 0

    for fold in folds:

        def run(index, start, end, run_settings, run_peak=None):
            return simulate(
                sets[index].signals,
                candles,
                instrument,
                run_settings,
                start=start,
                end=end,
                funding=funding,
                peak=run_peak,
                open_times=opens,
            )

        train = [
            metrics_of(run(i, fold.train_start, fold.train_end, settings)) for i in range(len(sets))
        ]
        eligible = [i for i, m in enumerate(train) if m.trades >= min_trades]
        chosen = max(eligible, key=lambda i: train[i].average_r) if eligible else default
        # Out of sample: the account carries over from the previous test period.
        carried = replace(settings, initial_balance=max(balance, Decimal("0.01")))
        test = run(chosen, fold.train_end, fold.test_end, carried, peak)
        results.append(
            FoldResult(fold, sets[chosen].params, bool(eligible), train[chosen], metrics_of(test))
        )
        trades.extend(test.trades)
        daily.extend(test.daily_equity)
        balance, peak = test.final_equity, test.peak_equity
        drawdown = max(drawdown, test.max_drawdown)
        in_market += test.bars_in_market
        total += test.bars_total
        if train[chosen].average_r is not None:
            train_r_sum += train[chosen].average_r * train[chosen].trades
            train_trades += train[chosen].trades

    combined = summarise(
        trades, settings.initial_balance, balance, daily, drawdown, in_market, total
    )
    in_sample = train_r_sum / train_trades if train_trades else None
    warnings = overfitting_warnings(in_sample, combined.average_r, combined.trades, min_trades)
    unselected = sum(not r.selected for r in results)
    if unselected:
        warnings.append(
            f"{unselected} of {len(results)} folds had no parameter set with {min_trades} "
            "training trades; the default set was used."
        )
    return WalkForwardResult(
        tuple(results), combined, tuple(daily), in_sample, len(sets), tuple(warnings)
    )
