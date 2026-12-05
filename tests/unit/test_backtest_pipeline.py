"""End to end on a small synthetic data set, offline."""

import asyncio
from datetime import date, timedelta
from pathlib import Path

import pytest

from conftest import SERIES, START, candle
from tradingbot.backtest.dataset import Dataset, aggregate, create_synthetic
from tradingbot.backtest.download import fetch_funding, fetch_range
from tradingbot.backtest.experiment import run_plan
from tradingbot.backtest.plan import BacktestPlan, load_plan
from tradingbot.backtest.report import write_report
from tradingbot.data.base import DataSourceError
from tradingbot.domain.timeframe import Timeframe

PLAN = {
    "exchange": "binance",
    "symbols": ["BTC/USDT:USDT"],
    "warmup_start": date(2024, 12, 25),
    "start": date(2025, 1, 1),
    "end": date(2025, 4, 1),
    "execution_timeframe": "5m",
    "train_months": 1,
    "test_months": 1,
    "min_trades": 5,
    "strategies": [
        {"name": "sma_crossover", "timeframe": "15m", "grid": {"fast": [10, 20]}},
        {"name": "opening_range_breakout", "timeframe": "15m"},
    ],
}


def test_committed_plan_is_valid():
    plan = load_plan(Path(__file__).resolve().parents[2] / "config" / "backtest.yaml")
    assert [len(s.parameter_sets()) for s in plan.strategies] == [9, 9, 6]
    for strategy in plan.strategies:
        assert strategy.parameter_sets()[0] == strategy.params


def test_synthetic_backtest_reports_every_run(tmp_path):
    plan = BacktestPlan.model_validate(PLAN)
    create_synthetic(plan, tmp_path / "data")
    data = Dataset(tmp_path / "data")
    results = run_plan(plan, data, workers=1, progress=lambda _: None)
    report = write_report(
        tmp_path / "out",
        plan,
        data,
        results,
        trades_directory=tmp_path / "trades",
        revision="test",
    )
    text = report.read_text(encoding="utf-8")
    assert text.startswith("# Backtest report - SYNTHETIC DATA")
    assert "not financial advice" in text
    for run in results:
        assert f"## {run.strategy} - {run.series}" in text
        assert run.metrics.trades > 0
    assert len(list((tmp_path / "out").glob("*.png"))) == len(results) == 2
    assert len((tmp_path / "out" / "summary.csv").read_text().splitlines()) == 5
    assert len(list((tmp_path / "trades").glob("*.csv"))) == 2

    target = next((tmp_path / "data").glob("*-15m.csv"))
    target.write_text(target.read_text() + "\n")
    with pytest.raises(DataSourceError, match="checksum"):
        Dataset(tmp_path / "data").verify()


def test_aggregate_builds_only_complete_candles():
    source = [candle(i, 100 + i) for i in range(7)]
    [first, second] = aggregate(source, Timeframe.M15)
    assert (first.open, first.close, first.volume) == (100, 102, 30)
    assert second.open_time == START + timedelta(minutes=15)


class History:
    max_page = 3

    async def fetch_candles(self, series, since, limit):
        return [c for c in (candle(i) for i in range(12) if i != 4) if c.open_time >= since][:limit]

    async def fetch_funding_rates(self, symbol, since):
        entries = [(START + timedelta(hours=8 * i), i) for i in range(10)]
        return [e for e in entries if e[0] >= since][:3]


def test_download_pages_through_history_and_keeps_holes():
    end = START + SERIES.timeframe.duration * 10
    candles = asyncio.run(fetch_range(History(), SERIES, START, end))
    assert [(c.open_time - START) // SERIES.timeframe.duration for c in candles] == [
        0,
        1,
        2,
        3,
        5,
        6,
        7,
        8,
        9,
    ]
    rates = asyncio.run(fetch_funding(History(), "X", START, START + timedelta(days=2)))
    assert [rate for _, rate in rates] == [0, 1, 2, 3, 4, 5]
