"""Run every strategy of a plan on every symbol, each with its own account."""

import os
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from tradingbot.backtest.dataset import Dataset
from tradingbot.backtest.metrics import Metrics, metrics_of
from tradingbot.backtest.plan import BacktestPlan, StrategyPlan
from tradingbot.backtest.signals import candidates, generate_outputs
from tradingbot.backtest.simulator import SimulationResult, simulate
from tradingbot.backtest.walkforward import (
    ParameterSet,
    WalkForwardResult,
    make_folds,
    walk_forward,
)
from tradingbot.data.csv_adapter import CsvAdapter
from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.instrument import Instrument
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.engine.outputs import AlertKind, HealthAlert, SignalCandidate, SuppressedIdea
from tradingbot.strategies.registry import create_strategy


@dataclass(frozen=True)
class SignalSet:
    signals: list[SignalCandidate]
    suppressed: Counter
    history_breaks: int


@dataclass(frozen=True)
class RunResult:
    strategy: str
    series: SeriesKey
    params: dict[str, Any]
    result: SimulationResult
    metrics: Metrics
    skipped: Counter
    suppressed: Counter
    history_breaks: int
    latency: list[tuple[int, Metrics]]
    walk_forward: WalkForwardResult


def _generate(task: tuple) -> SignalSet:
    path, funding, series, instrument, name, params, multiplier, start, end = task
    strategy = create_strategy(name, params, multiplier)
    engine = Engine([StrategyBinding(strategy, instrument, series)])
    if engine.required_funding() and funding is None:
        raise RuntimeError(f"{name} needs historical funding rates for {series.symbol}")
    files = {series.symbol: funding} if funding else {}
    outputs = generate_outputs(CsvAdapter({series: path}, files), engine)
    errors = [
        o for o in outputs if isinstance(o, HealthAlert) and o.kind is AlertKind.STRATEGY_ERROR
    ]
    if errors:
        raise RuntimeError(f"strategy failed during backtest: {errors[0].message}")
    suppressed = Counter(
        o.reason.value
        for o in outputs
        if isinstance(o, SuppressedIdea) and start <= o.candle_close_time < end
    )
    breaks = sum(isinstance(o, HealthAlert) and o.kind is AlertKind.SERIES_RESET for o in outputs)
    return SignalSet(candidates(outputs), suppressed, breaks)


def _tasks(
    plan: BacktestPlan, data: Dataset, strategy: StrategyPlan, series: SeriesKey, item: Instrument
) -> list[tuple]:
    start: datetime = plan.moment(plan.start)
    end: datetime = plan.moment(plan.end)
    return [
        (
            data.path(series),
            data.funding_file(series.symbol),
            series,
            item,
            strategy.name,
            p,
            plan.warmup_multiplier,
            start,
            end,
        )
        for p in strategy.parameter_sets()
    ]


def _simulate_default(
    latency: int, *, signals, candles, instrument, plan: BacktestPlan, funding, opens
) -> SimulationResult:
    return simulate(
        signals,
        candles,
        instrument,
        plan.settings(latency),
        start=plan.moment(plan.start),
        end=plan.moment(plan.end),
        funding=funding,
        open_times=opens,
    )


def run_plan(
    plan: BacktestPlan,
    data: Dataset,
    *,
    workers: int | None = None,
    progress: Callable[[str], None] = print,
) -> list[RunResult]:
    data.verify()
    start, end = plan.moment(plan.start), plan.moment(plan.end)
    folds = make_folds(start, end, plan.train_months, plan.test_months)
    jobs = []
    for symbol in plan.symbols:
        item = data.instrument(symbol)
        for strategy in plan.strategies:
            series = SeriesKey(symbol, strategy.timeframe)
            jobs.append((symbol, strategy, series, _tasks(plan, data, strategy, series, item)))

    flat = [task for *_, tasks in jobs for task in tasks]
    progress(f"generating signals: {len(flat)} engine runs")
    count = workers or min(8, os.cpu_count() or 1)
    if count == 1:
        generated = [_generate(task) for task in flat]
    else:
        with ProcessPoolExecutor(max_workers=count) as pool:
            generated = list(pool.map(_generate, flat))

    results: list[RunResult] = []
    offset = 0
    loaded: tuple | None = None
    for symbol, strategy, series, tasks in jobs:
        sets = generated[offset : offset + len(tasks)]
        offset += len(tasks)
        if loaded is None or loaded[0] != symbol:
            progress(f"loading execution candles: {symbol}")
            candles = data.candles(SeriesKey(symbol, plan.execution_timeframe))
            loaded = (symbol, candles, [c.open_time for c in candles])
        _, candles, opens = loaded
        item = data.instrument(symbol)
        funding = data.funding(symbol, start, end)
        progress(f"simulating {strategy.name} on {series}")

        run = partial(
            _simulate_default,
            signals=sets[0].signals,
            candles=candles,
            instrument=item,
            plan=plan,
            funding=funding,
            opens=opens,
        )

        result = run(plan.latency_seconds)
        comparison = [
            (seconds, metrics_of(run(seconds))) for seconds in plan.latency_comparison_seconds
        ]
        parameter_sets = [
            ParameterSet(params, found.signals)
            for params, found in zip(strategy.parameter_sets(), sets, strict=True)
        ]
        forward = walk_forward(
            parameter_sets,
            0,
            candles,
            item,
            plan.settings(),
            folds,
            funding=funding,
            min_trades=plan.min_trades,
        )
        results.append(
            RunResult(
                strategy.name,
                series,
                strategy.params,
                result,
                metrics_of(result),
                Counter(s.reason for s in result.skipped),
                sets[0].suppressed,
                sets[0].history_breaks,
                comparison,
                forward,
            )
        )
    return results


def data_days(plan: BacktestPlan) -> int:
    return (plan.moment(plan.end) - plan.moment(plan.start)) // timedelta(days=1)
